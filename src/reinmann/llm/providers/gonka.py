"""
src/reinmann/llm/providers/gonka.py — Gonka Broker OpenAI-compatible API provider.

Routes `zai-org/GLM-5.3-Flash` through `https://proxy.gonkabroker.com/v1` with:
  1. Shared process-wide 6 RPM sliding-window rate limiter per `(base_url, api_key)`
  2. Shared monthly balance/quota exhaustion cooldown (6h) so `FallbackModel` skips
     Gonka with zero wasted calls once the monthly credit is depleted
  3. OpenAI-compatible streaming with wall/idle timeout cleanup and `reasoning_content` merge.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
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

logger = logging.getLogger("reinmann.llm.gonka")

DEFAULT_URL = os.environ.get("GONKA_BASE_URL", "https://proxy.gonkabroker.com/v1")
DEFAULT_KEY = os.environ.get("GONKA_API_KEY", "")

_RPM_LOCK = threading.Lock()
_RPM_LIMITERS: dict[tuple[str, str], "_SlidingWindowRpmLimiter"] = {}
_QUOTA_LOCK = threading.Lock()
_QUOTA_COOLDOWN_UNTIL: dict[tuple[str, str], float] = {}

__all__ = ["GonkaModel"]


class _SlidingWindowRpmLimiter:
    """Thread-safe rolling 60s request-rate limiter honoring cancel_event."""

    def __init__(self, max_rpm: int = 6, window_s: float = 60.0) -> None:
        self.max_rpm = max(1, int(max_rpm))
        self.window_s = float(window_s)
        self._lock = threading.Lock()
        self._stamps: deque[float] = deque()

    def acquire(self, cancel_event=None) -> bool:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return False
            with self._lock:
                now = time.monotonic()
                cutoff = now - self.window_s
                while self._stamps and self._stamps[0] <= cutoff:
                    self._stamps.popleft()
                if len(self._stamps) < self.max_rpm:
                    self._stamps.append(now)
                    return True
                wait_s = max(0.05, (self._stamps[0] + self.window_s) - now + 0.05)
            if cancel_event is not None:
                if cancel_event.wait(min(wait_s, 1.0)):
                    return False
            else:
                time.sleep(min(wait_s, 1.0))


def _get_rpm_limiter(base_url: str, api_key: str, max_rpm: int = 6) -> _SlidingWindowRpmLimiter:
    key = (base_url.rstrip("/"), str(api_key or ""))
    with _RPM_LOCK:
        lim = _RPM_LIMITERS.get(key)
        if lim is None:
            lim = _SlidingWindowRpmLimiter(max_rpm=max_rpm)
            _RPM_LIMITERS[key] = lim
        return lim


def _is_quota_exhaustion(err_low: str) -> bool:
    return any(
        tok in err_low
        for tok in ("402", "insufficient", "balance", "credit", "quota", "monthly", "budget")
    )


class GonkaModel:
    """Gonka Broker OpenAI-compatible streaming provider with 6 RPM limiter and monthly cooldown."""

    def __init__(
        self,
        model_id: str = "zai-org/GLM-5.3-Flash",
        base_url: str = DEFAULT_URL,
        api_key: str = DEFAULT_KEY,
        family: str = "glm_5",
        max_context: int = 400000,
        max_concurrency: int = 2,
        max_rpm: int = 6,
        timeout: int = 120,
        max_num_predict: int = 16384,
        idle_timeout_s: float = 60.0,
    ) -> None:
        self.model_id = str(model_id).strip()
        self.base_url = (base_url or os.environ.get("GONKA_BASE_URL", DEFAULT_URL)).rstrip("/")
        self.api_key = (api_key or os.environ.get("GONKA_API_KEY", "")).strip()
        self.family = family
        self.max_context = int(max_context)
        self.max_concurrency = max(1, int(max_concurrency))
        self.max_rpm = max(1, int(max_rpm))
        self.timeout = max(15, int(timeout))
        self.max_num_predict = max(512, int(max_num_predict))
        self.idle_timeout_s = max(0.1, float(idle_timeout_s))
        self.last_truncated = False
        self.last_served_model = ""

        self._semaphore = threading.Semaphore(self.max_concurrency)
        self._rpm_limiter = _get_rpm_limiter(self.base_url, self.api_key, self.max_rpm)
        self._active_requests = 0
        self._stats_lock = threading.Lock()
        self._client = None

    def _cooldown_key(self) -> tuple[str, str]:
        return (self.base_url, self.api_key)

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
        with _QUOTA_LOCK:
            cd_left = max(0.0, _QUOTA_COOLDOWN_UNTIL.get(self._cooldown_key(), 0.0) - time.time())
        out: dict[str, Any] = {
            "model_id": self.model_id,
            "ok": bool(self.api_key) and cd_left <= 0.0,
            "url": self.base_url,
            "max_rpm": self.max_rpm,
            "cooldown_s": round(cd_left, 1),
        }
        if not self.api_key:
            out["error"] = "GONKA_API_KEY eksik"
        return out

    def _stream_once(self, client: Any, kwargs: dict[str, Any], cancel_event=None):
        """Streams a single Gonka chat completion with wall & idle timeout watchdog."""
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
        timeout_reason = [f"Gonka stream wall timeout ({wall_limit:.0f}s)"]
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
                    timeout_reason[0] = f"Gonka stream wall timeout ({wall_limit:.0f}s)"
                    timed_out_ev.set()
                    if not done_ev.is_set():
                        try:
                            stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    return
                if (now_t - last_activity[0]) > idle_limit:
                    timeout_reason[0] = f"Gonka stream idle timeout ({idle_limit:.0f}s)"
                    timed_out_ev.set()
                    if not done_ev.is_set():
                        try:
                            stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                    return

        threading.Thread(target=_watch, name="gonka-stream-watch", daemon=True).start()
        try:
            for chunk in stream:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("cancelled by race winner")
                now_t = time.perf_counter()
                if timed_out_ev.is_set():
                    raise TimeoutError(timeout_reason[0])
                if (now_t - call_t0) > wall_limit:
                    raise TimeoutError(f"Gonka stream wall timeout ({wall_limit:.0f}s)")
                if (now_t - last_activity[0]) > idle_limit:
                    raise TimeoutError(f"Gonka stream idle timeout ({idle_limit:.0f}s)")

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
            return Extracted(ParseStatus.REFUSED, error="Gonka API hatasi: GONKA_API_KEY eksik"), Usage()

        with _QUOTA_LOCK:
            if time.time() < _QUOTA_COOLDOWN_UNTIL.get(self._cooldown_key(), 0.0):
                return (
                    Extracted(
                        ParseStatus.REFUSED,
                        error="Gonka API hatasi: monthly balance/quota cooldown active",
                    ),
                    Usage(),
                )

        if not self._rpm_limiter.acquire(cancel_event=req.cancel_event):
            return Extracted(ParseStatus.REFUSED, error="cancelled by race winner"), Usage()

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
                err_low = str(exc).lower()
                if _is_quota_exhaustion(err_low):
                    with _QUOTA_LOCK:
                        _QUOTA_COOLDOWN_UNTIL[self._cooldown_key()] = time.time() + 21600.0
                    logger.warning("Gonka %s monthly quota/balance exhausted; enabling 6h cooldown.", self.model_id)
            finally:
                with self._stats_lock:
                    self._active_requests -= 1

            wall = time.perf_counter() - t0
            if data is None:
                return (
                    Extracted(ParseStatus.REFUSED, error=f"Gonka API hatasi: {last_err}"),
                    Usage(eval_s=round(wall, 3)),
                )

            content, reasoning, finish, u, raw_served = data
            served_label = raw_served or self.model_id
            if not served_label.startswith("gonka/"):
                served_label = f"gonka/{served_label}"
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
