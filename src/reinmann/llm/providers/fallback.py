"""
providers/fallback.py — birincil + yedek model saricisi.

NEDEN: Kaggle TPU v5e-8 oturumu yenilenirken Cloudflare Quick Tunnel da
duser; rol durmasin diye API yedegine (glm-5.3 / nemotron-550b) gecilir.

TETIKLER (yalnizca baglanti katmani hatalari — icerik hatasi YEDEKLEMEZ):
  - ConnectionError / TimeoutError / urllib.error.URLError
  - HTTP 502 Bad Gateway
  - Saglayicinin yuttugu REFUSED hatalari (orn. OllamaModel "sunucu: ...")

INV-13 (PROVENANCE)
  Yedek devreye girdiginde `.family` ve `.model_id` FIILEN cevap veren
  modelin degerlerine guncellenir; basarili yanitlarin `notes` alanina
  "FALLBACK primary=... active=..." eklenir. Zarf kurucu katman bu
  sayede birincil TPU adini degil, gercek ureticiyi yazar.
"""
from __future__ import annotations

import threading
import time
import urllib.error
from dataclasses import replace

from ...core.response import ParseStatus

__all__ = ["FallbackModel", "clear_slot_cooldowns"]

_SLOT_COOLDOWN_LOCK = threading.RLock()
_SLOT_COOLDOWN: dict[tuple[str, str, str], tuple[float, str]] = {}


def clear_slot_cooldowns() -> None:
    """Clears process-wide shared FallbackModel slot cooldowns (for tests)."""
    with _SLOT_COOLDOWN_LOCK:
        _SLOT_COOLDOWN.clear()

# Baglanti hatasi sayilan REFUSED metinleri (saglayici istisnayi yutmussa)
_UNREACHABLE_HINTS = ("sunucu", "502", "bad gateway", "timed out",
                      "connection", "unreachable", "http error 5",
                      "api hatasi", "error code: 400", "error code: 403", "error code: 404", "error code: 413", "error code: 429",
                      "error code: 503", "error code: 504", "error code: 529", "retired",
                      "no endpoints", "overloaded", "baglami asiyor",
                      "context length", "context_length", "maximum context",
                      "experiential api hatasi", "insufficient_credits",
                      "insufficient_quota", "getaddrinfo")


class FallbackModel:
    """Birincil model ulasilmazsa yedek modele gecen sarici.

    llm/base.py sozlesmesini uygular: health() ve generate(Request).
    """

    def __init__(self, primary, secondary,
                 primary_slot: str = "", secondary_slot: str = ""):
        self.primary = primary
        self.secondary = secondary
        self.primary_slot = primary_slot
        self.secondary_slot = secondary_slot
        self.fallback_count = 0
        self.last_switch_reason: str | None = None
        self._sticky_until: float = 0.0
        self._lock = threading.RLock()

    # ---------------------------------------------------------- ozellikler
    @property
    def family(self) -> str:
        """INV-13: FIILEN aktif olan modelin ailesi."""
        with self._lock:
            sw = self.last_switch_reason
        return getattr(self.secondary if sw else self.primary, "family", "unknown")

    @property
    def model_id(self) -> str:
        with self._lock:
            sw = self.last_switch_reason
        return getattr(self.secondary if sw else self.primary, "model_id", "unknown")

    @property
    def max_num_predict(self) -> int:
        """Aktif modelin GERCEK cikti tavanı (motor bunu istemek zorunda).

        Sabit 8192 istemek, tavani 16384 olan saglayicilarda ciktiyi yarida
        kesiyordu; kesilen Lean modulunun kapanis fence'i gelmedigi icin
        motor "NO_LEAN_BLOCK" deyip neredeyse-tam kaniti ATIYORDU.
        """
        with self._lock:
            sw = self.last_switch_reason
        active = self.secondary if sw else self.primary
        cap = getattr(active, "max_num_predict", None)
        if cap is None:
            cap = getattr(active, "MAX_NUM_PREDICT", None)
        try:
            return int(cap or 8192)
        except (TypeError, ValueError):
            return 8192

    def health(self) -> dict:
        h = dict(self.primary.health())
        sec_health = None
        if self.secondary is not None:
            try:
                sec_health = self.secondary.health()
            except Exception as exc:
                sec_health = {"ok": False, "error": str(exc)}
        with self._lock:
            h["fallback_slot"] = self.secondary_slot
            h["fallback_count"] = self.fallback_count
            h["last_switch_reason"] = self.last_switch_reason
        if sec_health is not None:
            h["secondary_health"] = sec_health
        return h

    # --------------------------------------------------------------- uretim
    @staticmethod
    def _looks_unreachable(ex) -> bool:
        if ex.status != ParseStatus.REFUSED:
            return False
        err = (ex.error or "").lower()
        return any(h in err for h in _UNREACHABLE_HINTS)

    def _cooldown_key(self) -> tuple[str, str, str] | None:
        if not self.primary_slot:
            return None
        return (
            str(self.primary_slot),
            type(self.primary).__name__,
            str(getattr(self.primary, "model_id", "") or ""),
        )

    def generate(self, req):
        """Once birincil; baglanti hatasinda yedek. Icerik hatalari
        (TRUNCATED, SCHEMA_INVALID) YEDEGE GITMEZ — onlar ajan katmaninin
        retry politikasina aittir."""
        now_m = time.monotonic()
        with self._lock:
            sticky = now_m < self._sticky_until
            sticky_reason = self.last_switch_reason or "sticky fallback cooldown"
        slot_key = self._cooldown_key()
        if not sticky and slot_key is not None:
            with _SLOT_COOLDOWN_LOCK:
                entry = _SLOT_COOLDOWN.get(slot_key)
                if entry is not None:
                    if now_m < entry[0]:
                        sticky = True
                        sticky_reason = entry[1] or "shared slot fallback cooldown"
                    else:
                        _SLOT_COOLDOWN.pop(slot_key, None)
        if sticky:
            return self._use_secondary(req, sticky_reason, refresh_sticky=False)

        try:
            ex, usage = self.primary.generate(req)
        except (ConnectionError, TimeoutError, urllib.error.URLError) as exc:
            return self._use_secondary(req, f"{type(exc).__name__}: {exc}")
        if self._looks_unreachable(ex):
            return self._use_secondary(req, ex.error or "REFUSED")
        # Birincil saglikli calistiysa yedek isareti temizlenir
        with self._lock:
            if self.last_switch_reason:
                self.last_switch_reason = None
            self._sticky_until = 0.0
        if slot_key is not None:
            with _SLOT_COOLDOWN_LOCK:
                _SLOT_COOLDOWN.pop(slot_key, None)
        return ex, usage

    def _use_secondary(self, req, reason: str, *, refresh_sticky: bool = True):
        if self.secondary is None:
            from ...core.response import Extracted
            from ..base import Usage
            return Extracted(ParseStatus.REFUSED,
                             error=f"birincil ulasilmaz + yedek yok: {reason}"), \
                Usage()
        reason_low = (reason or "").lower()
        is_ctx_only = any(
            tok in reason_low for tok in ("baglami asiyor", "context length", "context_length", "maximum context")
        )
        is_slow_or_limited = any(
            tok in reason_low
            for tok in ("timeout", "timed out", "overloaded", "503", "504", "529", "429")
        )
        sticky_s = 1800.0 if is_slow_or_limited else 600.0
        if "zai-glm-4.7-flash" in str(self.primary_slot or "").lower():
            sticky_s = min(sticky_s, 120.0)
        slot_key = self._cooldown_key()
        until = time.monotonic() + sticky_s if (refresh_sticky and not is_ctx_only) else 0.0
        with self._lock:
            self.fallback_count += 1
            self.last_switch_reason = reason
            if refresh_sticky and not is_ctx_only:
                self._sticky_until = until
        if refresh_sticky and not is_ctx_only and slot_key is not None:
            with _SLOT_COOLDOWN_LOCK:
                _SLOT_COOLDOWN[slot_key] = (until, reason)
        sec_id = str(getattr(self.secondary, "model_id", "") or "").lower()
        sec_req = req
        if sec_req is not None:
            if "ergo" not in sec_id and int(getattr(sec_req, "num_predict", 0) or 0) > 16384:
                sec_req = replace(sec_req, num_predict=16384)
            if (
                "kimi" not in sec_id
                and getattr(sec_req, "enable_thinking", None) is None
            ):
                sec_req = replace(sec_req, enable_thinking=False)
        ex, usage = self.secondary.generate(sec_req)
        ex.notes.append(
            f"FALLBACK primary={self.primary_slot} active={self.secondary_slot} "
            f"reason={reason[:120]}")
        return ex, usage
