"""
llm/providers/experiential.py — Experiential Cloud API saglayicisi (Amazon Ergo 1.0 :free vb.).

OpenAI Chat Completions uyumlu Experiential Cloud ag gecidi
(`https://api.experientiallabs.ai/v1`) icin saglayici.
Yerel sistem DNS sunucusu SERVFAIL donerse Cloudflare/Google DNS-over-HTTPS (DoH)
yedegi yalnizca `socket.gaierror` durumunda devreye girer.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
from typing import Any

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from ...core.response import Extracted, ParseStatus, extract, merge_reasoning
from ..base import Request, Usage

logger = logging.getLogger("reinmann.llm.experiential")

DEFAULT_URL = os.environ.get("EXPLABS_BASE_URL", "https://api.experientiallabs.ai/v1")
DEFAULT_KEY = os.environ.get("EXPLABS_API_KEY", "")

_DOH_LOCK = threading.Lock()
_DOH_INSTALLED = False
_DOH_CACHE: dict[str, tuple[float, list[str]]] = {}
_DOH_TTL_S = 300.0

_DAILY_LIMIT_LOCK = threading.Lock()
_SHARED_DAILY_LIMIT_UNTIL: dict[tuple[str, str], float] = {}


def _resolve_via_doh(host: str) -> list[str]:
    """Resolves A records via Cloudflare/Google DoH when OS DNS fails with gaierror."""
    import httpx

    endpoints = (
        ("https://1.1.1.1/dns-query", {"name": host, "type": "A"}),
        ("https://dns.google/resolve", {"name": host, "type": "A"}),
    )
    for url, params in endpoints:
        try:
            with httpx.Client(timeout=6.0) as client:
                resp = client.get(url, params=params, headers={"accept": "application/dns-json"})
                if resp.status_code != 200:
                    continue
                ans = resp.json().get("Answer") or []
                ips = [str(a["data"]).strip() for a in ans if a.get("type") == 1 and a.get("data")]
                if ips:
                    return ips
        except Exception:  # noqa: BLE001
            continue
    return []


def install_doh_dns_fallback() -> None:
    """Installs a thread-safe idempotent `socket.getaddrinfo` DoH fallback on `gaierror` only."""
    global _DOH_INSTALLED
    with _DOH_LOCK:
        if _DOH_INSTALLED:
            return
        orig_getaddrinfo = socket.getaddrinfo

        def _patched_getaddrinfo(host: Any, port: Any, family: int = 0, type: int = 0, proto: int = 0, flags: int = 0):
            try:
                return orig_getaddrinfo(host, port, family, type, proto, flags)
            except socket.gaierror:
                if not host:
                    raise
                h = host.decode("utf-8", errors="ignore") if isinstance(host, bytes) else str(host)
                now = time.monotonic()
                with _DOH_LOCK:
                    cached = _DOH_CACHE.get(h)
                ips: list[str]
                if cached is not None and (now - cached[0]) < _DOH_TTL_S:
                    ips = cached[1]
                else:
                    ips = _resolve_via_doh(h)
                    if ips:
                        with _DOH_LOCK:
                            _DOH_CACHE[h] = (now, ips)
                if not ips:
                    raise
                return orig_getaddrinfo(ips[0], port, family, type, proto, flags)

        socket.getaddrinfo = _patched_getaddrinfo  # type: ignore[assignment]
        _DOH_INSTALLED = True


def is_free_experiential_model(model_id: str) -> bool:
    """Verifies zero-cost `:free` Experiential Cloud tier."""
    return (model_id or "").strip().endswith(":free")


class ExperientialModel:
    """Experiential Cloud uzerinden OpenAI-uyumlu model (yalnizca `:free` katmani)."""

    def __init__(
        self,
        model_id: str = "ergo-1.0:free",
        base_url: str = DEFAULT_URL,
        api_key: str = DEFAULT_KEY,
        family: str = "ergo",
        max_context: int = 1050000,
        max_concurrency: int = 8,
        timeout: int = 180,
        max_num_predict: int = 65536,
    ) -> None:
        if not is_free_experiential_model(model_id) and os.environ.get("REINMANN_ALLOW_PAID_EXPERIENTIAL") != "1":
            raise ValueError(
                f"Parali Experiential modeli yasaklandi (yalnizca :free kullanilir): {model_id}"
            )
        install_doh_dns_fallback()
        self.model_id = model_id.strip()
        self.base_url = (base_url or DEFAULT_URL).rstrip("/")
        self.api_key = (api_key or os.environ.get("EXPLABS_API_KEY", "")).strip()
        self.family = family
        self.max_context = int(max_context)
        self.max_concurrency = max(1, int(max_concurrency))
        self.timeout = max(15, int(timeout))
        self.max_num_predict = max(1024, int(max_num_predict))
        self.last_truncated = False
        self.last_served_model = ""

        self._semaphore = threading.Semaphore(self.max_concurrency)
        self._active_requests = 0
        self._stats_lock = threading.Lock()
        self._client = None
        self._daily_limit_until = 0.0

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
                        read=min(wall_t, 120.0),
                        write=60.0,
                        pool=30.0,
                    ),
                    max_retries=0,
                )
            return self._client

    def health(self) -> dict[str, Any]:
        """Experiential API erisimini ve model mevcudiyetini teyit eder."""
        out: dict[str, Any] = {"model_id": self.model_id, "ok": False, "url": self.base_url}
        if not self.api_key:
            out["error"] = "EXPLABS_API_KEY tanimli degil"
            return out
        try:
            client = self._get_client()
            models = client.models.list()
            ids = [m.id for m in models.data]
            base_id = self.model_id[:-5] if self.model_id.endswith(":free") else self.model_id
            out["available"] = (self.model_id in ids) or (base_id in ids)
            out["ok"] = bool(out["available"])
            out["total_models"] = len(ids)
        except Exception as exc:  # noqa: BLE001
            out["error"] = f"{type(exc).__name__}: {exc}"
        return out

    def generate(self, req: Request) -> tuple[Extracted, Usage]:
        """Akisli Chat Completions cagrisini yurutur; gizli reasoning butceyi doldurursa 1 kez otomatik buyutur."""
        ex, usage, used_max = self._generate_once(req)
        empty_length = (
            req.schema is None
            and ex.finish_reason == "length"
            and not (ex.content or "").strip()
        )
        if empty_length and req.cancel_event is None and used_max < self.max_num_predict:
            grown = min(self.max_num_predict, max(32768, used_max * 2))
            retry_req = Request(
                prompt=req.prompt,
                system=req.system,
                num_predict=grown,
                temperature=req.temperature,
                top_p=req.top_p,
                seed=req.seed,
                num_ctx=req.num_ctx,
                schema=req.schema,
                reproducible=req.reproducible,
                enable_thinking=False if grown >= self.max_num_predict else req.enable_thinking,
                cancel_event=req.cancel_event,
            )
            ex2, usage2, _ = self._generate_once(retry_req, max_tokens_override=grown)
            usage.prompt_tokens += usage2.prompt_tokens
            usage.completion_tokens += usage2.completion_tokens
            usage.eval_s = round(usage.eval_s + usage2.eval_s, 3)
            usage.served_model = usage2.served_model or usage.served_model
            if (ex2.content or "").strip() or ex2.ok:
                ex2.notes.append(f"butce {used_max}->{grown} ile tamamlandi")
                return ex2, usage
            return ex2, usage
        return ex, usage

    def _generate_once(
        self, req: Request, max_tokens_override: int | None = None
    ) -> tuple[Extracted, Usage, int]:
        """Tek akisli Chat Completions denemesi; kota biterse hizla yedek zincire dusurur."""
        if req.cancel_event is not None and req.cancel_event.is_set():
            return Extracted(ParseStatus.REFUSED, error="cancelled by race winner"), Usage(), 0
        now_ts = time.time()
        with self._stats_lock:
            inst_until = self._daily_limit_until
        with _DAILY_LIMIT_LOCK:
            org_until = _SHARED_DAILY_LIMIT_UNTIL.get((self.base_url, self.api_key), 0.0)
            mod_until = _SHARED_DAILY_LIMIT_UNTIL.get((self.base_url, f"{self.api_key}::{self.model_id}"), 0.0)
        if now_ts < max(inst_until, org_until, mod_until):
            return (
                Extracted(
                    ParseStatus.REFUSED,
                    error="Experiential API hatasi: daily free limit cooldown active",
                ),
                Usage(),
                0,
            )

        temp = 0.0 if req.reproducible else req.temperature
        messages: list[dict[str, str]] = []
        if req.system:
            messages.append({"role": "system", "content": req.system})
        messages.append({"role": "user", "content": req.prompt})

        est_prompt = len((req.system or "") + (req.prompt or "")) // 4
        available = self.max_context - est_prompt
        if available < 256:
            return (
                Extracted(
                    ParseStatus.REFUSED,
                    error=f"istem baglami asiyor: tahmini istem {est_prompt} token, baglam {self.max_context} token",
                ),
                Usage(),
                0,
            )
        req_budget = max_tokens_override if max_tokens_override is not None else req.num_predict
        max_tokens = min(req_budget, self.max_num_predict, max(1024, available))
        client = self._get_client()

        with self._semaphore:
            with self._stats_lock:
                self._active_requests += 1
            t0 = time.perf_counter()
            data: tuple[str, str, str | None, Any, str] | None = None
            last_err: Exception | None = None

            try:
                for attempt in range(2):
                    if req.cancel_event is not None and req.cancel_event.is_set():
                        last_err = InterruptedError("cancelled by race winner")
                        break
                    stream = None
                    try:
                        kwargs: dict[str, Any] = {
                            "model": self.model_id,
                            "messages": messages,
                            "max_tokens": max_tokens,
                            "temperature": temp,
                            "stream": True,
                            "stream_options": {"include_usage": True},
                        }
                        if req.enable_thinking is False:
                            kwargs["reasoning_effort"] = "low"
                        if temp > 0.0:
                            kwargs["top_p"] = req.top_p
                        if req.seed is not None:
                            kwargs["seed"] = req.seed

                        stream = client.chat.completions.create(**kwargs)
                        content_parts: list[str] = []
                        reasoning_parts: list[str] = []
                        finish: str | None = None
                        usage_obj: Any = None
                        served_model = ""

                        for chunk in stream:
                            if req.cancel_event is not None and req.cancel_event.is_set():
                                raise InterruptedError("cancelled by race winner")
                            chunk_usage = getattr(chunk, "usage", None)
                            if chunk_usage is not None:
                                usage_obj = chunk_usage
                            chunk_model = getattr(chunk, "model", None)
                            if chunk_model:
                                served_model = str(chunk_model)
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
                                if think:
                                    reasoning_parts.append(think)
                            if getattr(choices[0], "finish_reason", None):
                                finish = choices[0].finish_reason

                        data = (
                            "".join(content_parts),
                            "".join(reasoning_parts),
                            finish,
                            usage_obj,
                            served_model,
                        )
                        break
                    except InterruptedError as exc:
                        last_err = exc
                        break
                    except Exception as exc:  # noqa: BLE001
                        last_err = exc
                        err_msg = str(exc)
                        err_low = err_msg.lower()
                        non_retryable = any(
                            tok in err_low
                            for tok in (
                                "insufficient_credits",
                                "insufficient_quota",
                                "daily free limit",
                                "daily limit",
                                "org_token_rate_limit_day",
                                "tokens per utc day",
                                "rate_limit_day",
                                "401",
                                "402",
                                "403",
                                "404",
                            )
                        )
                        is_org_daily = any(
                            tok in err_low
                            for tok in ("org_token_rate_limit_day", "tokens per utc day", "rate_limit_day")
                        )
                        is_mod_daily = ("daily free limit" in err_low) or ("daily limit" in err_low)
                        if is_org_daily or is_mod_daily:
                            until_ts = time.time() + 1800.0
                            with self._stats_lock:
                                self._daily_limit_until = until_ts
                            with _DAILY_LIMIT_LOCK:
                                key = (
                                    (self.base_url, self.api_key)
                                    if is_org_daily
                                    else (self.base_url, f"{self.api_key}::{self.model_id}")
                                )
                                _SHARED_DAILY_LIMIT_UNTIL[key] = until_ts
                        transient = (not non_retryable) and any(
                            tok in err_low for tok in ("429", "502", "503", "504", "overloaded")
                        )
                        if transient and attempt == 0:
                            sleep_s = 1.5
                            logger.warning(
                                "Experiential %s transient error (retrying in %.1fs): %s",
                                self.model_id,
                                sleep_s,
                                err_msg[:180],
                            )
                            if req.cancel_event is not None:
                                if req.cancel_event.wait(sleep_s):
                                    last_err = InterruptedError("cancelled by race winner")
                                    break
                            else:
                                time.sleep(sleep_s)
                            continue
                        break
                    finally:
                        if stream is not None:
                            try:
                                stream.close()
                            except Exception:  # noqa: BLE001
                                pass
            finally:
                with self._stats_lock:
                    self._active_requests -= 1

            wall = time.perf_counter() - t0
            if data is None:
                return (
                    Extracted(ParseStatus.REFUSED, error=f"Experiential API hatasi: {last_err}"),
                    Usage(eval_s=round(wall, 3)),
                    max_tokens,
                )

            content, reasoning, finish, u, raw_served = data
            served_label = raw_served or self.model_id
            if not served_label.startswith("experiential/"):
                served_label = f"experiential/{served_label}"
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
            return ex, usage, max_tokens
