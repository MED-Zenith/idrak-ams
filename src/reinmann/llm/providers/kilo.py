"""
src/reinmann/llm/providers/kilo.py — Kilo Gateway OpenAI-compatible API provider.

Supports free-tier Kilo routing (`kilo-auto/free`, `*:free`) through
`https://api.kilo.ai/api/gateway/` with strict free-model enforcement, streaming
wall/idle timeout cleanup, `reasoning` merge, and fast-fail on 429/503/timeout.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
    _AMS_ENV = Path(__file__).resolve().parents[4] / ".env"
    if _AMS_ENV.exists():
        load_dotenv(_AMS_ENV)
    load_dotenv()
except ImportError:
    pass

from ...core.response import Extracted, ParseStatus, extract, merge_reasoning
from ..base import Request, Usage

logger = logging.getLogger("reinmann.llm.kilo")

DEFAULT_URL = os.environ.get("KILOCODE_BASE_URL", "https://api.kilo.ai/api/gateway/")
DEFAULT_KEY = os.environ.get("KILOCODE_API_KEY", "")

__all__ = ["is_free_kilo_model", "KiloModel"]


def is_free_kilo_model(model_id: str) -> bool:
    """Returns True only for free-tier Kilo models (ending in `/free` or `:free`)."""
    mid = str(model_id or "").strip().lower()
    return mid.endswith("/free") or mid.endswith(":free")


class KiloModel:
    """Kilo Gateway OpenAI-compatible streaming provider enforcing zero-cost models."""

    def __init__(
        self,
        model_id: str = "kilo-auto/free",
        base_url: str = DEFAULT_URL,
        api_key: str = DEFAULT_KEY,
        family: str = "kilo_auto",
        max_context: int = 262144,
        max_concurrency: int = 4,
        timeout: int = 120,
        max_num_predict: int = 16384,
        idle_timeout_s: float = 60.0,
    ) -> None:
        if not is_free_kilo_model(model_id) and os.environ.get("REINMANN_ALLOW_PAID_KILO") != "1":
            raise ValueError(
                f"Parali Kilo modeli yasaklandi (yalnizca /free veya :free): {model_id}"
            )
        self.model_id = str(model_id).strip()
        raw_url = (base_url or os.environ.get("KILOCODE_BASE_URL", DEFAULT_URL)).strip()
        self.base_url = raw_url.rstrip("/") + "/"
        self.api_key = (api_key or os.environ.get("KILOCODE_API_KEY", "")).strip()
        self.family = family
        self.max_context = int(max_context)
        self.max_concurrency = max(1, int(max_concurrency))
        self.timeout = max(15, int(timeout))
        self.max_num_predict = max(512, int(max_num_predict))
        self.idle_timeout_s = max(0.1, float(idle_timeout_s))
        self.last_truncated = False
        self.last_served_model = ""

        self._semaphore = threading.Semaphore(self.max_concurrency)
        self._active_requests = 0
        self._stats_lock = threading.Lock()
        self._client = None

    def _get_client(self):
        with self._stats_lock:
            if self._client is None:
                import httpx
                from openai import OpenAI

                wall_t = float(self.timeout)
                self._client = OpenAI(
                    base_url=self.base_url,
                    api_key=self.api_key,
                    timeout=httpx.Timeout(
                        timeout=wall_t,
                        connect=30.0,
                        read=min(wall_t, 90.0),
                        write=60.0,
                        pool=30.0,
                    ),
                    max_retries=0,
                    default_headers={"User-Agent": "Reinmann/1.0"},
                )
            return self._client

    def health(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "model_id": self.model_id,
            "ok": bool(self.api_key),
            "url": self.base_url,
            "max_concurrency": self.max_concurrency,
        }
        if not self.api_key:
            out["error"] = "KILOCODE_API_KEY eksik"
        return out

    def _stream_once(self, client: Any, kwargs: dict[str, Any], cancel_event=None):
        """Streams a single Kilo Gateway completion with wall & idle timeout watchdog."""
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("cancelled by race winner")

        call_t0 = time.perf_counter()
        wall_limit = min(float(self.timeout), 45.0) if cancel_event is not None else float(self.timeout)
        idle_limit = min(wall_limit, float(getattr(self, "idle_timeout_s", 60.0)))
        stream = client.chat.completions.create(**dict(kwargs, stream=True))
        if cancel_event is not None and cancel_event.is_set():
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
            raise InterruptedError("cancelled by race winner")

        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        finish = None
        usage_obj = None
        served_model = ""
        done_ev = threading.Event()
        timed_out_ev = threading.Event()
        last_activity = [call_t0]
        timeout_reason = [f"Kilo stream wall timeout ({wall_limit:.0f}s)"]
        wait_step = min(0.5, max(0.05, idle_limit / 4.0))

        def _watch() -> None:
            while not done_ev.is_set():
                if cancel_event is not None and cancel_event.wait(timeout=min(0.2, wait_step)):
                    if not done_ev.is_set():
                        try:
                            stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    return
                elif cancel_event is None and done_ev.wait(timeout=wait_step):
                    return
                now_t = time.perf_counter()
                if (now_t - call_t0) > wall_limit:
                    timeout_reason[0] = f"Kilo stream wall timeout ({wall_limit:.0f}s)"
                    timed_out_ev.set()
                    if not done_ev.is_set():
                        try:
                            stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    return
                if (now_t - last_activity[0]) > idle_limit:
                    timeout_reason[0] = f"Kilo stream idle timeout ({idle_limit:.0f}s)"
                    timed_out_ev.set()
                    if not done_ev.is_set():
                        try:
                            stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    return

        threading.Thread(target=_watch, name="kilo-stream-watch", daemon=True).start()
        try:
            for chunk in stream:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("cancelled by race winner")
                now_t = time.perf_counter()
                if timed_out_ev.is_set():
                    raise TimeoutError(timeout_reason[0])
                if (now_t - call_t0) > wall_limit:
                    raise TimeoutError(f"Kilo stream wall timeout ({wall_limit:.0f}s)")
                if (now_t - last_activity[0]) > idle_limit:
                    raise TimeoutError(f"Kilo stream idle timeout ({idle_limit:.0f}s)")

                cu = getattr(chunk, "usage", None)
                if cu is not None:
                    usage_obj = cu
                    last_activity[0] = time.perf_counter()
                cm = getattr(chunk, "model", None)
                if cm:
                    served_model = str(cm)
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is not None:
                    piece = getattr(delta, "content", None) or ""
                    think = (
                        getattr(delta, "reasoning_content", None)
                        or getattr(delta, "reasoning", None)
                        or ""
                    )
                    if piece:
                        content_parts.append(piece)
                        last_activity[0] = time.perf_counter()
                    if think:
                        reasoning_parts.append(think)
                        last_activity[0] = time.perf_counter()
                fr = getattr(choices[0], "finish_reason", None)
                if fr:
                    finish = fr
                    last_activity[0] = time.perf_counter()
        except Exception:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("cancelled by race winner")
            if timed_out_ev.is_set():
                raise TimeoutError(timeout_reason[0])
            raise
        finally:
            done_ev.set()
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("cancelled by race winner")
        if timed_out_ev.is_set():
            raise TimeoutError(timeout_reason[0])
        return ("".join(content_parts), "".join(reasoning_parts), finish, usage_obj, served_model)

    def _generate_once(self, req: Request) -> tuple[Extracted, Usage]:
        if req.cancel_event is not None and req.cancel_event.is_set():
            return Extracted(ParseStatus.REFUSED, error="cancelled by race winner"), Usage()
        if not self.api_key:
            return Extracted(ParseStatus.REFUSED, error="Kilo API hatasi: KILOCODE_API_KEY eksik"), Usage()

        temp = 0.0 if req.reproducible else req.temperature
        messages: list[dict[str, str]] = []
        if req.system:
            messages.append({"role": "system", "content": req.system})
        messages.append({"role": "user", "content": req.prompt})

        max_tokens = min(int(req.num_predict or self.max_num_predict), self.max_num_predict)
        kwargs: dict[str, Any] = {
            "model": self.model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temp,
        }
        if temp > 0.0 and req.top_p is not None:
            kwargs["top_p"] = req.top_p

        client = self._get_client()
        with self._semaphore:
            if req.cancel_event is not None and req.cancel_event.is_set():
                return Extracted(ParseStatus.REFUSED, error="cancelled by race winner"), Usage()
            with self._stats_lock:
                self._active_requests += 1
            t0 = time.perf_counter()
            data = None
            last_err: Exception | None = None
            try:
                data = self._stream_once(client, kwargs, cancel_event=req.cancel_event)
            except Exception as exc:
                last_err = exc
            finally:
                with self._stats_lock:
                    self._active_requests -= 1

            wall = time.perf_counter() - t0
            if data is None:
                return (
                    Extracted(ParseStatus.REFUSED, error=f"Kilo API hatasi: {last_err}"),
                    Usage(eval_s=round(wall, 3)),
                )

            content, reasoning, finish, u, raw_served = data
            served_label = raw_served or self.model_id
            if not served_label.startswith("kilo/"):
                served_label = f"kilo/{served_label}"
            self.last_served_model = served_label
            raw = merge_reasoning(content, reasoning)

            pt = int(getattr(u, "prompt_tokens", 0) or 0)
            ct = int(getattr(u, "completion_tokens", 0) or 0)
            usage_estimated = False
            if not pt and not ct:
                pt = sum(len(str(m.get("content") or "")) for m in messages) // 4
                ct = len(raw) // 4
                usage_estimated = True

            usage = Usage(
                prompt_tokens=pt,
                completion_tokens=ct,
                eval_s=round(wall, 3),
                tok_s=round(ct / wall, 2) if wall > 0 else 0.0,
                served_model=served_label,
            )
            ex = extract(raw=raw, schema=req.schema, done_reason=finish)
            self.last_truncated = ex.status == ParseStatus.TRUNCATED
            if usage_estimated:
                ex.notes.append("usage kestirimi (gateway usage donmedi)")
            return ex, usage

    def generate(self, req: Request) -> tuple[Extracted, Usage]:
        return self._generate_once(req)
