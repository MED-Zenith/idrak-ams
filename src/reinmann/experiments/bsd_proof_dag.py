"""
src/reinmann/experiments/bsd_proof_dag.py — Zero-Escape Rooted BSD Proof DAG.

Kalıcı `goal_dag.json` üzerinde açık düğümlere kilitli BSD ispat motoru.
Kökler `Statement.WeakBSDAll` ve `Statement.StrongBSDAll` (kanonik `formal-conjectures`
tanımlarının evrensel nicelemeleri — Statement.lean'e dışa import, yeniden tanımlanmaz).

Temel garantiler:
  - Asla kalıcı `BEKLEME` kilidine düşmez: düğümler adil öncelik sırasıyla (sabitlenmiş
    düğümler → en az denenen / en yakın kısmi taslağı olan yapraklar) sürekli işlenir.
  - Her doğrulanmış indirgeme (`VERIFIED_REDUCTION`) Gate 4 + Gate 4.5 (Anti-Vacuity)
    sondalarından geçer; 2–4 anlamlı, hedef kadar zor olmayan ve boş olmayan alt hedef açar.
  - Kernel Modus Ponens (`propagate`): tüm kardeş çocukları `CLOSED` olan her `REDUCED`
    ebeveyn Lean kernel'ında otomatik kapatılır ve köke doğru yayılır.
  - En iyi kısmi taslak (`best_partial_draft`) dalgalar boyunca korunur.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from reinmann.experiments.bsd_kernel_engine import (
    BSDKernelSubmissionWall,
    BSDTarget,
)
from reinmann.experiments.p_vs_np_v6_kernel_engine import WallSubmissionResult
from reinmann.verify.process_guard import atomic_write_text_safe, cross_process_file_lock

MAX_DAG_DEPTH = 4
MAX_OPEN_DYNAMIC_LEAVES = 32
MAX_CHILDREN_PER_REDUCTION = 4
MAX_STALE_DRAFT_FAILURES = 4

WEAK_ROOT_FALLBACK_IDS = ("ROOT_WEAK_BSD", "ROOT_WEAK_BSD_DIRECT")
REPEAT_STREAK_LIMIT = 3

# Yalnız Lean derleme/kernel aşamasına ulaşmış denemeler "tam deneme" sayılır; statik
# tarama, spesifikasyon ve model/sağlayıcı hataları matematiksel başarısızlık değildir.
MATHEMATICAL_VERIFICATION_STAGES = frozenset({
    "GATE_3_LAKE_BUILD",
    "GATE_4_KERNEL_LOCK",
    "GATE_5_AXIOM_AUDIT",
    "GATE_6_NON_TRIVIALITY",
    "GATE_7_PROMOTION_BUILD",
})

# Grafikte Weak köklerinden bağlantısı bulunmayan ama Weak yükümlülüğüne hizmet eden
# yardımcı altyapı hedefleri. Her kayıt hangi Weak yükümlülüğüne hizmet ettiğini açıkça taşır.
SUPPORT_ROLE_LINKS: dict[str, dict[str, str]] = {
    "SEED_MORDELL_WEIL_RAT": {
        "serves": "ROOT_WEAK_BSD",
        "reason": (
            "Statement.WeakBSDAll ifadesindeki `Module.finrank ℤ E.Point` terimi E(ℚ)'nın sonlu "
            "üretilmiş olmasını gerektirir; ℚ üzerindeki Mordell–Weil bu Weak yükümlülüğünün "
            "altyapısıdır."
        ),
    },
}


def _count_lean_errors(diagnostics: str) -> int:
    if not diagnostics or not diagnostics.strip():
        return 0
    cnt = len(re.findall(r":\s*error(?:\([^)]*\))?:", diagnostics))
    return cnt if cnt > 0 else 1


_DIAG_HEADER_RE = re.compile(
    r"^\s*(?P<loc>\S.*?:\d+:\d+:)\s*(?:error|warning|info)(?:\([^)]*\))?:\s*(?P<msg>.*)$"
)
_DIAG_ANY_HEADER_RE = re.compile(
    r"^\s*\S.*?:\d+:\d+:\s*(?:error|warning|info)(?:\([^)]*\))?:"
)
_SOURCE_QUOTE_RE = re.compile(r"^\s*\d+\s*\|")
_BARE_ERROR_HEADERS = frozenset({
    "type mismatch",
    "application type mismatch",
    "unknown identifier",
    "unknown constant",
    "unsolved goals",
    "failed to synthesize",
    "invalid argument",
    "ambiguous, possible interpretations",
})


def _first_diagnostic_block(diagnostics: str) -> str:
    """İlk tanının başlığını ve çok satırlı gövdesini döndürür; sonraki tanıya geçmez."""
    lines = diagnostics.splitlines()
    start = -1
    header = ""
    for i, line in enumerate(lines):
        m = _DIAG_HEADER_RE.match(line)
        if m:
            start = i
            header = m.group("msg")
            break
    if start < 0:
        return diagnostics
    body = [header]
    for line in lines[start + 1:]:
        if _DIAG_ANY_HEADER_RE.match(line):
            break
        if _SOURCE_QUOTE_RE.match(line):
            continue
        body.append(line)
    return "\n".join(body)


def normalize_first_lean_error(diagnostics: str) -> str:
    """İlk esas Lean hatasının tüm tanı gövdesini dosya yolu ve konum olmadan normalize eder.

    Beklenen ve verilen tipler korunur; yalnızca dosya yolu ve satır/sütun bilgisi temizlenir.
    Yalnızca başlık kalmışsa (ör. sadece "Type mismatch") yeterli bilgi yok sayılır ve boş döner.
    """
    if not diagnostics or not diagnostics.strip():
        return ""
    msg = _first_diagnostic_block(diagnostics)
    msg = re.sub(r"[A-Za-z]:\\[^\s:]+", "<path>", msg)
    msg = re.sub(r"(?<![\w<])/(?:[\w.\-]+/)+[\w.\-]+", "<path>", msg)
    msg = re.sub(r"[\w./\\-]+\.lean\b", "<path>", msg)
    msg = re.sub(r"\s+at\s+\S+:\d+:\d+", "", msg)
    msg = re.sub(r":\d+:\d+", "", msg)
    msg = re.sub(r"\s+", " ", msg).strip()
    msg = msg[:600]
    if not msg or msg.strip(". ").lower() in _BARE_ERROR_HEADERS:
        return ""
    return msg


_DIAG_HEADER_PARTS_RE = re.compile(
    r"^\s*(?P<file>\S.*?):(?P<line>\d+):(?P<col>\d+):\s*(?P<sev>error|warning|info)"
    r"(?:\((?P<tag>[^)]*)\))?:\s*(?P<msg>.*)$"
)
_UNKNOWN_NAME_RE = re.compile(
    r"Unknown (?:constant|identifier)\s+[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?",
    flags=re.IGNORECASE,
)
_TACTIC_FAILED_RE = re.compile(r"^(?:unknown\s+)?tactic\s+`([^`]+)`", flags=re.IGNORECASE)


def _first_error_block(diagnostics: str) -> tuple[dict[str, Any], list[str]]:
    """İlk `error` tanısının başlığını ve gövdesini döndürür; uyarı/bilgi tanıları atlanır."""
    lines = (diagnostics or "").splitlines()
    for i, line in enumerate(lines):
        m = _DIAG_HEADER_PARTS_RE.match(line)
        if not m or m.group("sev") != "error":
            continue
        body: list[str] = []
        for nxt in lines[i + 1:]:
            if _DIAG_ANY_HEADER_RE.match(nxt):
                break
            if _SOURCE_QUOTE_RE.match(nxt):
                continue
            body.append(nxt)
        header = {
            "file": m.group("file"),
            "line": int(m.group("line")),
            "column": int(m.group("col")),
            "severity": m.group("sev"),
            "tag": m.group("tag") or "",
            "message": m.group("msg").strip(),
        }
        return header, body
    return {}, []


def _count_error_headers(diagnostics: str) -> int:
    return sum(
        1
        for line in (diagnostics or "").splitlines()
        if (m := _DIAG_HEADER_PARTS_RE.match(line)) and m.group("sev") == "error"
    )


def _extract_local_hypotheses(body: list[str]) -> list[str]:
    out: list[str] = []
    for line in body:
        s = line.strip()
        if not s or s.startswith("case "):
            continue
        m = re.match(r"^([A-Za-z_][^\s:]*)\s*:\s*(.+)$", s)
        if m:
            out.append(f"{m.group(1)} : {m.group(2)}")
        if len(out) >= 12:
            break
    return out


def _extract_type_mismatch_fields(body: list[str]) -> dict[str, str]:
    out = {"given_type": "", "expected_type": "", "offending_expr": "", "application": ""}
    idx_has = idx_exp = idx_app = -1
    for i, line in enumerate(body):
        s = line.strip()
        if idx_has < 0 and s == "has type":
            idx_has = i
        elif idx_has >= 0 and idx_exp < 0 and s.startswith("but is expected to have type"):
            idx_exp = i
        elif idx_exp >= 0 and idx_app < 0 and s == "in the application":
            idx_app = i
    if idx_has >= 0:
        out["offending_expr"] = " ".join(x.strip() for x in body[:idx_has] if x.strip())
        end = idx_exp if idx_exp >= 0 else len(body)
        out["given_type"] = " ".join(x.strip() for x in body[idx_has + 1:end] if x.strip())
    if idx_exp >= 0:
        end = idx_app if idx_app >= 0 else len(body)
        out["expected_type"] = " ".join(x.strip() for x in body[idx_exp + 1:end] if x.strip())
    if idx_app >= 0:
        out["application"] = " ".join(x.strip() for x in body[idx_app + 1:] if x.strip())
    return out


def _nearby_lines(lean_code: str, line_no: int, radius: int = 3) -> str:
    if not lean_code or not line_no:
        return ""
    lines = lean_code.splitlines()
    lo = max(1, line_no - radius)
    hi = min(len(lines), line_no + radius)
    return "\n".join(f"{i:4d} | {lines[i - 1]}" for i in range(lo, hi + 1))


_DIAGNOSIS_ACTIONS = {
    "UNKNOWN_IDENTIFIER": (
        "The name below does not exist. At most three INDEX CANDIDATES are given with module and "
        "signature; they are candidates only and are NOT Lean-verified for this project — compile "
        "before relying on one."
    ),
    "TYPE_MISMATCH": (
        "Given type and expected type are shown side by side. Change ONLY the offending expression; "
        "leave the rest of the proof as it is."
    ),
    "TYPECLASS_SYNTHESIS": (
        "A type-class instance could not be synthesized. Supply the instance or restate the step so "
        "that an existing instance applies."
    ),
    "OPEN_GOAL": (
        "Only the remaining goal and the local hypotheses listed above are in scope. Close the goal "
        "with an existing declaration or an explicit local argument."
    ),
    "TACTIC": (
        "The tactic step below failed. Adjust only that step using the local hypotheses listed above."
    ),
    "SYNTAX": "Syntax error at the reported location; fix the token and the nearby lines shown.",
    "ENVIRONMENT": "Environment/import problem — NOT recorded as a mathematical failure.",
    "TIMEOUT": "Timeout — NOT recorded as a mathematical failure.",
    "NO_ERROR": "No error diagnostic found — NOT recorded as a mathematical failure.",
    "NO_DIAGNOSTIC": "No diagnostic at all — NOT recorded as a mathematical failure.",
    "UNKNOWN": "Ambiguous diagnostic; no class asserted and no field invented.",
}


def diagnose_first_lean_error(
    diagnostics: str,
    *,
    lean_code: str = "",
    error_count: int | None = None,
) -> dict[str, Any]:
    """İlk esas Lean hatasından yapılandırılmış tanı üretir; eksik alanı uydurmaz.

    `normalize_first_lean_error` ile aynı tanı ayrıştırmasını kullanır, ancak uyarı/bilgi
    tanılarını atlayıp ilk `error` tanısını esas alır. Çıkarılamayan alanlar boş bırakılır ve
    `missing_fields` içinde listelenir.
    """
    header, body = _first_error_block(diagnostics)
    block_text = "\n".join(body).strip()
    signals: list[str] = []
    low_all = (diagnostics or "").lower()
    if "timeout" in low_all:
        signals.append("TIMEOUT")
    if "object file" in low_all or "unknown module prefix" in low_all or "unknown package" in low_all:
        signals.append("ENVIRONMENT")

    result: dict[str, Any] = {
        "class": "UNKNOWN",
        "severity": header.get("severity", ""),
        "location": (
            {"file": header["file"], "line": header["line"], "column": header["column"]}
            if header
            else {}
        ),
        "message": header.get("message", ""),
        "missing_name": "",
        "given_type": "",
        "expected_type": "",
        "offending_expr": "",
        "application": "",
        "open_goal": "",
        "failing_tactic": "",
        "local_hypotheses": [],
        "nearby_lines": "",
        "error_count": error_count if isinstance(error_count, int) else _count_error_headers(diagnostics),
        "non_mathematical_signals": signals,
        "action": "",
        "missing_fields": [],
        "block": block_text[:1200],
    }

    if not header:
        any_header = any(
            _DIAG_HEADER_PARTS_RE.match(line) for line in (diagnostics or "").splitlines()
        )
        if not (diagnostics or "").strip():
            result["class"] = "NO_DIAGNOSTIC"
        elif any_header:
            result["class"] = "NO_ERROR"
        else:
            result["class"] = "UNKNOWN"
        result["action"] = _DIAGNOSIS_ACTIONS[result["class"]]
        return result

    msg = header["message"]
    low = msg.lower()
    tag = (header.get("tag") or "").lower()
    missing: list[str] = []

    if tag == "lean.unknownidentifier" or low.startswith("unknown constant") or low.startswith("unknown identifier"):
        result["class"] = "UNKNOWN_IDENTIFIER"
        m = _UNKNOWN_NAME_RE.search(f"{msg}\n{block_text}")
        result["missing_name"] = m.group(1) if m else ""
        if not result["missing_name"]:
            missing.append("missing_name")
    elif "type mismatch" in low:
        result["class"] = "TYPE_MISMATCH"
        fields = _extract_type_mismatch_fields(body)
        result.update(fields)
        for key in ("given_type", "expected_type", "offending_expr"):
            if not result[key]:
                missing.append(key)
    elif "failed to synthesize" in low or tag == "lean.synthinstancefailed":
        result["class"] = "TYPECLASS_SYNTHESIS"
        result["expected_type"] = next((x.strip() for x in body if x.strip()), "")
        if not result["expected_type"]:
            missing.append("expected_type")
    elif _TACTIC_FAILED_RE.match(msg) or "unknown tactic" in low or "simp made no progress" in low:
        result["class"] = "TACTIC"
        m = _TACTIC_FAILED_RE.match(msg)
        result["failing_tactic"] = m.group(1) if m else ""
        result["local_hypotheses"] = _extract_local_hypotheses(body)
        if not result["failing_tactic"]:
            missing.append("failing_tactic")
    elif "unsolved goals" in low:
        result["class"] = "OPEN_GOAL"
        result["open_goal"] = block_text[:800]
        result["local_hypotheses"] = _extract_local_hypotheses(body)
        if not result["open_goal"]:
            missing.append("open_goal")
    elif "timeout" in low:
        result["class"] = "TIMEOUT"
    elif (
        "object file" in low
        or "unknown module prefix" in low
        or "unknown package" in low
        or "does not exist" in low
    ):
        result["class"] = "ENVIRONMENT"
    elif "unexpected token" in low or low.startswith("expected token") or (
        low.startswith("expected") and " got" in low
    ):
        result["class"] = "SYNTAX"
        result["nearby_lines"] = _nearby_lines(lean_code, header["line"])
        if not result["nearby_lines"]:
            missing.append("nearby_lines")

    result["missing_fields"] = missing
    result["action"] = _DIAGNOSIS_ACTIONS.get(result["class"], _DIAGNOSIS_ACTIONS["UNKNOWN"])
    return result


_LEAN_STRING_RE = re.compile(
    r'r(#+)"(?:[^"]|"(?!#))*"\1'
    r'|"(?:\\.|[^"\\])*"'
    r"|'(?:\\.|[^'\\\s])'"
)
_DECL_KEYWORDS = (
    "theorem",
    "lemma",
    "def",
    "abbrev",
    "instance",
    "example",
    "structure",
    "class",
    "inductive",
    "opaque",
    "axiom",
)
_DECL_RE = re.compile(
    r"(?<![A-Za-z0-9_'.])(?:" + "|".join(_DECL_KEYWORDS) + r")(?![\w'])\s+"
    r"([A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*)"
)


def _mask_string_literals(code: str) -> tuple[str, list[str]]:
    """Lean metin ve karakter sabitlerini yer tutucuyla gizler; içerikleri olduğu gibi döner."""
    literals: list[str] = []

    def _keep(match: "re.Match[str]") -> str:
        literals.append(match.group(0))
        return f"\x00STR{len(literals) - 1}\x00"

    return _LEAN_STRING_RE.sub(_keep, code), literals


def _temporary_declaration_names(masked_code: str, attempt_id: str) -> list[str]:
    """Bu adayda BİLDİRİLMİŞ ve deneme kimliğini taşıyan niteliksiz adlar.

    Yalnız bildirim konumundaki adlar adaydır; başka bir lemmanın adının içinde geçen
    kimlik aday sayılmaz. Nitelikli (`Foo.bar`) bildirim adları belirsiz olduğu için atlanır.
    """
    ids = {attempt_id, re.sub(r"[^A-Za-z0-9_]", "_", attempt_id)}
    ids = {i for i in ids if i}
    names: list[str] = []
    for m in _DECL_RE.finditer(masked_code):
        name = m.group(1)
        if "." in name:
            continue
        if any(i in name for i in ids) and name not in names:
            names.append(name)
    return names


def normalize_proof_body(
    lean_code: str,
    *,
    attempt_namespace: str = "",
    attempt_id: str = "",
) -> str:
    """Gönderilen Lean adayının yorumdan ve boşluk farkından arındırılmış gövdesi.

    Yalnız iki sistem üretimi ad kararlı hale getirilir: doğrulanmış dış ad alanı
    (`BSD.Verified.Attempt_*`) ve bu adayda bildirilmiş tek geçici bildirim adı — ikisi de
    yalnızca tam ad sınırında, açık referanslarıyla birlikte. Gerçek lemma adları, hipotezler,
    metin sabitleri ve ispat içeriği olduğu gibi korunur. Deneme kimliğini taşıyan birden çok
    bildirim adı varsa ya da ad nitelikliyse durum belirsizdir ve hiçbir ad eşitlenmez.

    Bu özet ispat eşdeğerliği kanıtı değildir; yalnızca aynı gönderim biçimini tanımak içindir.
    `r#"..."#` ham metin sabitleri, normal metin sabitleri ve tek karakterlik sabitler maskelenir;
    `r"..."` biçimi normal metin sabiti olarak ele alınır.
    """
    if not lean_code or not lean_code.strip():
        return ""
    code = re.sub(r"/-.*?-/", " ", lean_code, flags=re.S)
    code = re.sub(r"--[^\n]*", " ", code)
    masked, literals = _mask_string_literals(code)

    if attempt_id and attempt_id.strip():
        names = _temporary_declaration_names(masked, attempt_id)
        if len(names) == 1:
            masked = re.sub(
                r"(?<![A-Za-z0-9_'])" + re.escape(names[0]) + r"(?![A-Za-z0-9_'])",
                "<TMP_DECL>",
                masked,
            )

    if attempt_namespace and attempt_namespace.strip():
        masked = re.sub(
            r"(?<![A-Za-z0-9_'.])" + re.escape(attempt_namespace) + r"(?![A-Za-z0-9_'])",
            "<ATTEMPT_NS>",
            masked,
        )

    masked = re.sub(r"\s+", " ", masked).strip()
    for i, lit in enumerate(literals):
        masked = masked.replace(f"\x00STR{i}\x00", lit)
    return masked


def proof_body_fingerprint(
    lean_code: str,
    *,
    attempt_namespace: str = "",
    attempt_id: str = "",
) -> str:
    """Aynı normalize edilmiş ispat gövdesi için aynı, farklı gövde için farklı özet."""
    body = normalize_proof_body(
        lean_code,
        attempt_namespace=attempt_namespace,
        attempt_id=attempt_id,
    )
    if not body:
        return ""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def statement_digest(lean_type: str) -> str:
    """Hedef ifadesinin tamamının kararlı özeti (boşluk farkları hariç)."""
    norm = re.sub(r"\s+", " ", (lean_type or "").strip())
    if not norm:
        return ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]



def _slug_id(text: str, max_len: int = 18) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")
    return (cleaned[:max_len] or "SUB").upper()


def _norm_lean_type(expr: str) -> str:
    return re.sub(r"\s+", " ", (expr or "").strip())


_TRANSPARENT_REASONS = frozenset({"NO_WALL_SUBMISSION", "PROVIDER_ERROR", "NETWORK_ERROR"})
_PROVIDER_CODE_RE = re.compile(
    r"PROVIDER|NETWORK|TIMEOUT|RATE_LIMIT|HTTP_|CONNECTION|API_ERROR|MODEL_EXCEPTION|MODEL_ERROR",
    re.IGNORECASE,
)


def _attempt_kind(entry: dict[str, Any], *, worker_focus: str = "") -> str:
    """Denemeyi sınıflandırır: FULL (matematiksel tam deneme), TRANSPARENT (sağlayıcı/ağ hatası,
    seriyi bozmaz) veya BREAK (seriyi yeniden başlatır)."""
    sig = entry.get("repeat_signature")
    if not isinstance(sig, dict):
        if entry.get("accepted"):
            return "BREAK"
        blob = f"{entry.get('rejection_code') or ''} {str(entry.get('rejection_detail') or '')[:160]}"
        return "TRANSPARENT" if _PROVIDER_CODE_RE.search(blob) else "BREAK"
    reason = str(sig.get("non_mathematical_reason") or "")
    if reason in _TRANSPARENT_REASONS:
        return "TRANSPARENT"
    if reason:
        return "BREAK"
    if worker_focus and str(sig.get("worker_focus") or "") != worker_focus:
        return "BREAK"
    method = str(sig.get("method") or "")
    basis = str(sig.get("method_basis") or "")
    err = str(sig.get("essential_error") or "")
    digest = str(sig.get("statement_digest") or "")
    ec = sig.get("error_count")
    if not (
        sig.get("is_full_attempt")
        and basis == "normalized_proof_body"
        and method
        and err
        and digest
        and isinstance(ec, int)
    ):
        return "BREAK"
    return "FULL"


def _series_row(entry: dict[str, Any]) -> dict[str, Any]:
    sig = entry["repeat_signature"]
    return {
        "attempt_id": str(entry.get("attempt_id") or ""),
        "mode": str(sig.get("mode") or ""),
        "method": str(sig.get("method") or ""),
        "essential_error": str(sig.get("essential_error") or ""),
        "statement_digest": str(sig.get("statement_digest") or ""),
        "error_count": int(sig.get("error_count")),
        "verified_modules": sig.get("verified_modules"),
    }


def _same_series(prev: dict[str, Any], row: dict[str, Any]) -> bool:
    return (
        row["method"] == prev["method"]
        and row["essential_error"] == prev["essential_error"]
        and row["statement_digest"] == prev["statement_digest"]
        and row["error_count"] >= prev["error_count"]
    )


@dataclass
class BsdNode:
    node_id: str
    title: str
    lean_type: str
    status: str = "OPEN"  # OPEN | REDUCED | CLOSED
    depth: int = 0
    parent_id: str | None = None
    child_ids: list[str] = field(default_factory=list)
    closed_by: str = ""             # terfi edilen modül adı
    closed_theorem: str = ""        # tam nitelikli kilit teoremi adı
    closed_at: float = 0.0
    attempts: int = 0               # toplam saldırı sayısı
    failed_attempts: int = 0        # ardışık başarısız deneme sayısı
    stale_failures: int = 0         # kısmi taslağı iyileştirmeyen deneme sayısı
    last_rejection: str = ""        # son red kodu
    reduction_theorem: str = ""     # tam nitelikli indirgeme teoremi adı (REDUCED için)
    reduction_module: str = ""      # indirgeme modülü adı
    reduction_premises: list[str] = field(default_factory=list)
    challenge_target: str = ""      # "weakBSD" | "strongBSD" | ""
    millennium_halt: bool = False
    pinned: bool = False            # kullanıcı Web UI'dan önceliklendirdiyse
    human_hint: str = ""            # kullanıcı Web UI'dan matematiksel ipucu eklediyse
    best_partial_draft: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BsdNode:
        known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _default_nodes() -> list[BsdNode]:
    now = time.time()
    hasse_weil_rat = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], "
        "∃ L : ℂ → ℂ, HasseWeil.HasMeromorphicContinuation E L"
    )
    weak_bsd_given_cont = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), "
        "HasseWeil.HasMeromorphicContinuation E L → "
        "meromorphicOrderAt L 1 = Module.finrank ℤ E.Point"
    )
    mordell_weil_finite = (
        "∀ {K : Type} [Field K] [NumberField K] [DecidableEq K] "
        "(E : WeierstrassCurve.Affine K) [E.IsElliptic], Module.Finite ℤ E.Point"
    )
    mordell_weil_rat = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], Module.Finite ℤ E.Point"
    )
    return [
        BsdNode(
            node_id="ROOT_WEAK_BSD",
            title="Root Target: Statement.WeakBSDAll (L-serisi mertebesi = Mordell–Weil rankı, ℚ üzerinde)",
            lean_type="_root_.Statement.WeakBSDAll",
            status="REDUCED",
            depth=0,
            parent_id=None,
            child_ids=["SEED_HASSE_WEIL_RAT", "SEED_WEAK_BSD_GIVEN_CONT"],
            reduction_theorem="BSD.Core.weak_bsd_of_continuation_and_order",
            reduction_module="BSD.Core",
            reduction_premises=[hasse_weil_rat, weak_bsd_given_cont],
            challenge_target="weakBSD",
            millennium_halt=True,
            notes=[
                "WeakBSD tanımı %100 sorry-free (Gate 5 temiz).",
                "BSD.Core.weak_bsd_of_continuation_and_order ile Hasse–Weil devamı + mertebe=rank ayrıştırmasına indirgendi.",
            ],
            created_at=now,
        ),
        BsdNode(
            node_id="SEED_HASSE_WEIL_RAT",
            title="Hasse–Weil Meromorfik Devamı (ℚ üzerinde eliptik eğriler — Modülerlik teoremi sonucu)",
            lean_type=hasse_weil_rat,
            status="OPEN",
            depth=1,
            parent_id="ROOT_WEAK_BSD",
            notes=[
                "Bilinen teorem (Wiles / Breuil–Conrad–Diamond–Taylor modülerlik); Lean ifadesi %100 sorry-free.",
                "BSD.Core.hasse_weil_meromorphic_of_analytic ile analitik devamdan doğrudan çıkarılabilir.",
            ],
            created_at=now + 0.01,
        ),
        BsdNode(
            node_id="SEED_WEAK_BSD_GIVEN_CONT",
            title="Weak BSD Çekirdeği: ord_{s=1} L(E,s) = rank E(ℚ) (Hasse–Weil devamı verildiğinde)",
            lean_type=weak_bsd_given_cont,
            status="OPEN",
            depth=1,
            parent_id="ROOT_WEAK_BSD",
            notes=[
                "Weak BSD'nin asıl derin çekirdeği; %100 sorry-free Lean ifadesi.",
                "Saldırı kolları: rank=0 ve rank=1 (Gross–Zagier + Kolyvagin), GRH altında koşulsuz Dokchitser–Dokchitser paritesi, Selmer rank sınırları, Alpöge teta-lift / Rallis / seesaw teknikleri.",
            ],
            created_at=now + 0.02,
        ),
        BsdNode(
            node_id="ROOT_WEAK_BSD_DIRECT",
            title="Alternatif Birleşik Cephe: Statement.WeakBSDAll (doğrudan veya yeni ayrıştırma)",
            lean_type="_root_.Statement.WeakBSDAll",
            status="OPEN",
            depth=1,
            parent_id=None,
            challenge_target="weakBSD",
            millennium_halt=True,
            notes=[
                "Kısıtsız alternatif WeakBSDAll saldırı cephesi; kapanırsa ROOT_WEAK_BSD otomatik kapanır.",
            ],
            created_at=now + 0.03,
        ),
        BsdNode(
            node_id="SEED_MORDELL_WEIL_RAT",
            title="Mordell–Weil Teoremi (ℚ üzerinde: E(ℚ) sonlu üretilmiş abelyen gruptur)",
            lean_type=mordell_weil_rat,
            status="OPEN",
            depth=1,
            parent_id="SEED_MORDELL_WEIL_FINITE",
            notes=[
                "Bilinen klasik teorem (Mordell 1922); %100 sorry-free Lean ifadesi.",
                "Doğal ayrıştırma: Zayıf Mordell–Weil (E(ℚ)/2E(ℚ) sonlu) + naif/kanonik yükseklik inişi (descent).",
            ],
            created_at=now + 0.04,
        ),
        BsdNode(
            node_id="SEED_MORDELL_WEIL_FINITE",
            title="Genel Mordell–Weil Sonluluğu (sayı cisimleri K üzerinde Module.Finite ℤ E.Point)",
            lean_type=mordell_weil_finite,
            status="OPEN",
            depth=1,
            parent_id="ROOT_STRONG_BSD",
            notes=[
                "formal-conjectures/Wikipedia/EllipticCurveRank.lean:68'de `mordell_weil` şu an sorry'li.",
                "Bu düğüm sorusuz kanıtlandığında StrongBSD zincirindeki sorryAx bağımlılığı kalkar.",
            ],
            created_at=now + 0.05,
        ),
        BsdNode(
            node_id="ROOT_STRONG_BSD",
            title="Root Target: Statement.StrongBSDAll (analitik devam + Sha sonluluğu + önder katsayı formülü)",
            lean_type="_root_.Statement.StrongBSDAll",
            status="OPEN",
            depth=0,
            parent_id=None,
            child_ids=["SEED_MORDELL_WEIL_FINITE"],
            challenge_target="strongBSD",
            millennium_halt=True,
            notes=[
                "NOT: StrongBSD'nin formal-conjectures tanımı bsdQuotient üzerinden sorry'li EllipticCurveRank.mordell_weil'e bağlı.",
                "Öncelikli temiz saldırı hedefi ROOT_WEAK_BSD ve SEED_MORDELL_WEIL_RAT/FINITE cepheleridir.",
            ],
            created_at=now + 0.06,
        ),
    ]


def _is_classical_known_node(n: BsdNode) -> bool:
    """Identifies 1922-2001 known classical infrastructure nodes so higher-rank focus can skip them reversibly."""
    nid = str(n.node_id or "")
    return (
        nid in ("SEED_HASSE_WEIL_RAT", "ROOT_WEAK_BSD_DIRECT_STEP1")
        or nid.startswith("SEED_MORDELL_WEIL_")
        or ("_ORDERZERO" in nid)
        or ("_ORDERONE" in nid)
    )


def _is_micro_closable_node(n: BsdNode) -> bool:
    """Identifies bottom-up pure algebra / complex-analysis leaves that do not require unbuilt Mathlib arithmetic."""
    lt = str(n.lean_type or "")
    if ("WeierstrassCurve" in lt) or ("HasseWeil" in lt):
        return False
    is_pure_algebra = ("(M : Type)" in lt) or bool(re.search(r"\bAddCommGroup\s+[A-Za-z_]", lt))
    is_pure_analytic = ("Meromorphic " in lt) or ("meromorphicOrderAt" in lt)
    return is_pure_algebra or is_pure_analytic


class BSDProofDAG:
    """Thread-safe persistent Zero-Escape Rooted BSD Proof DAG."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.nodes: dict[str, BsdNode] = {}
        self.node_order: list[str] = []
        self._load()

    def _dag_lock(self):
        return cross_process_file_lock(
            self.path.with_suffix(".lock"),
            timeout_s=60.0,
            stale_s=180.0,
        )

    def _load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                    nodes_raw = raw.get("nodes", {}) if isinstance(raw, dict) else {}
                    if isinstance(nodes_raw, dict) and nodes_raw:
                        # Auto-migrate legacy 5-node deadlocked DAG if detected (zero closed/reduced progress)
                        is_legacy = (
                            "SEED_STRONG_IMPLIES_WEAK" in nodes_raw
                            and "SEED_HASSE_WEIL_RAT" not in nodes_raw
                            and all(str(v.get("status", "OPEN")) == "OPEN" for v in nodes_raw.values())
                        )
                        if not is_legacy:
                            self.node_order = list(raw.get("node_order") or list(nodes_raw.keys()))
                            self.nodes = {k: BsdNode.from_dict(v) for k, v in nodes_raw.items()}
                            return
                except Exception:
                    pass
            defaults = _default_nodes()
            self.nodes = {n.node_id: n for n in defaults}
            self.node_order = [n.node_id for n in defaults]
            self.save()

    def reload(self) -> None:
        """Reloads `goal_dag.json` from disk so cross-process UI edits (pin/hint) are never missed."""
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                nodes_raw = raw.get("nodes", {}) if isinstance(raw, dict) else {}
                if isinstance(nodes_raw, dict) and nodes_raw:
                    self.node_order = list(raw.get("node_order") or list(nodes_raw.keys()))
                    self.nodes = {k: BsdNode.from_dict(v) for k, v in nodes_raw.items()}
            except Exception:
                pass

    def save(self, *, preserve_external_user_fields: bool = True) -> None:
        with self._lock:
            with self._dag_lock():
                if preserve_external_user_fields and self.path.exists():
                    try:
                        disk_raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                        disk_nodes = disk_raw.get("nodes", {}) if isinstance(disk_raw, dict) else {}
                        if isinstance(disk_nodes, dict):
                            for nid, dval in disk_nodes.items():
                                cur = self.nodes.get(nid)
                                if cur is None or not isinstance(dval, dict):
                                    continue
                                # Preserve live Web UI edits to human_hint and pinned (unless node just closed)
                                if cur.status != "CLOSED" and "pinned" in dval:
                                    cur.pinned = bool(dval.get("pinned", cur.pinned))
                                if "human_hint" in dval:
                                    cur.human_hint = str(dval.get("human_hint") or "")
                    except Exception:
                        pass

                ordered_ids = [nid for nid in self.node_order if nid in self.nodes]
                for nid in self.nodes:
                    if nid not in ordered_ids:
                        ordered_ids.append(nid)
                self.node_order = ordered_ids
                payload = {
                    "counts": self.counts(),
                    "node_order": self.node_order,
                    "nodes": {nid: self.nodes[nid].to_dict() for nid in self.node_order},
                    "updated_at": time.time(),
                }
                atomic_write_text_safe(
                    self.path,
                    json.dumps(payload, ensure_ascii=False, indent=2),
                )

    def counts(self) -> dict[str, int]:
        with self._lock:
            vals = list(self.nodes.values())
            return {
                "total": len(vals),
                "open": sum(1 for n in vals if n.status == "OPEN"),
                "reduced": sum(1 for n in vals if n.status == "REDUCED"),
                "closed": sum(1 for n in vals if n.status == "CLOSED"),
                "open_dynamic_leaves": self.count_open_dynamic_leaves(),
            }

    def count_open_dynamic_leaves(self) -> int:
        with self._lock:
            return sum(1 for n in self.nodes.values() if n.status == "OPEN" and n.depth > 1)

    def open_nodes(self) -> list[BsdNode]:
        with self._lock:
            return [BsdNode.from_dict(self.nodes[nid].to_dict()) for nid in self.node_order
                    if nid in self.nodes and self.nodes[nid].status == "OPEN"]

    def get_node(self, node_id: str) -> BsdNode | None:
        with self._lock:
            n = self.nodes.get(node_id)
            return BsdNode.from_dict(n.to_dict()) if n is not None else None

    def target_of(self, node: BsdNode) -> BSDTarget:
        return BSDTarget(
            target_id=node.node_id,
            lean_type=node.lean_type,
            millennium_halt=bool(node.millennium_halt or node.node_id in ("ROOT_WEAK_BSD", "ROOT_STRONG_BSD")),
        )

    def allow_reduction_for_node(self, node_id: str) -> bool:
        with self._lock:
            node = self.nodes.get(node_id)
            if node is None:
                return False
            if node.depth >= MAX_DAG_DEPTH:
                return False
            if self.count_open_dynamic_leaves() >= MAX_OPEN_DYNAMIC_LEAVES:
                return False
            return True

    def ancestor_types(self, node_id: str) -> list[str]:
        with self._lock:
            out: list[str] = []
            seen: set[str] = set()
            cur = self.nodes.get(node_id)
            while cur and cur.parent_id and cur.parent_id not in seen:
                seen.add(cur.parent_id)
                parent = self.nodes.get(cur.parent_id)
                if parent:
                    out.append(parent.lean_type)
                cur = parent
            return out

    def ancestor_reduction_modules(self, node_id: str) -> list[str]:
        with self._lock:
            out: list[str] = []
            seen: set[str] = set()
            cur = self.nodes.get(node_id)
            while cur and cur.parent_id and cur.parent_id not in seen:
                seen.add(cur.parent_id)
                parent = self.nodes.get(cur.parent_id)
                if parent and parent.reduction_module:
                    out.append(parent.reduction_module)
                cur = parent
            return out

    def _ancestor_ids(self, node_id: str) -> set[str]:
        out: set[str] = {node_id}
        cur = self.nodes.get(node_id)
        while cur and cur.parent_id and cur.parent_id not in out:
            out.add(cur.parent_id)
            cur = self.nodes.get(cur.parent_id)
        return out

    def _descendant_ids(self, node_id: str) -> set[str]:
        out: set[str] = set()
        queue = list(self.nodes.get(node_id).child_ids if node_id in self.nodes else [])
        while queue:
            cid = queue.pop(0)
            if cid in out or cid not in self.nodes:
                continue
            out.add(cid)
            queue.extend(self.nodes[cid].child_ids or [])
        return out

    def _downward_edges(self) -> dict[str, set[str]]:
        """İndirgeme bağlantıları (ebeveyn → çocuk). `child_ids` ve `parent_id` birlikte okunur;
        kimlik öneki bağımlılık sayılmaz."""
        edges: dict[str, set[str]] = {}
        for nid, n in self.nodes.items():
            for cid in (n.child_ids or []):
                if cid in self.nodes:
                    edges.setdefault(nid, set()).add(cid)
            pid = str(n.parent_id or "")
            if pid and pid in self.nodes:
                edges.setdefault(pid, set()).add(nid)
        return edges

    def weak_scope(self) -> dict[str, Any]:
        """Weak BSD kapsamı: iki Weak kökünden indirgeme bağlantılarıyla erişilen açık düğümler.

        Kapanmış dalın altına inilmez; ortak yaprak bir kez sayılır; bağlantısı bilinmeyen
        düğüm silinmez, gerekçesiyle seçim dışında raporlanır.
        """
        with self._lock:
            edges = self._downward_edges()
            weak_roots = [
                nid for nid in self.node_order
                if nid in self.nodes and str(self.nodes[nid].challenge_target or "") == "weakBSD"
            ]
            if not weak_roots:
                weak_roots = [nid for nid in WEAK_ROOT_FALLBACK_IDS if nid in self.nodes]
            strong_roots = [
                nid for nid in self.node_order
                if nid in self.nodes and str(self.nodes[nid].challenge_target or "") == "strongBSD"
            ]

            def _reach(start_ids: list[str], *, allow_closed: bool) -> dict[str, dict[str, Any]]:
                seen: dict[str, dict[str, Any]] = {}
                stack = [(sid, (sid,)) for sid in reversed(start_ids)]
                while stack:
                    nid, path = stack.pop()
                    if nid in seen:
                        seen[nid]["shared"] = True
                        continue
                    node = self.nodes.get(nid)
                    if node is None:
                        continue
                    if node.status == "CLOSED" and not allow_closed:
                        seen[nid] = {"path": list(path), "via": "weak_root", "closed": True, "shared": False}
                        continue
                    seen[nid] = {
                        "path": list(path),
                        "via": "weak_root",
                        "closed": node.status == "CLOSED",
                        "shared": False,
                    }
                    for cid in sorted(edges.get(nid, ())):
                        stack.append((cid, path + (cid,)))
                return seen

            live = _reach(weak_roots, allow_closed=False)
            full = _reach(weak_roots, allow_closed=True)
            strong = _reach(strong_roots, allow_closed=False)

            for sid, meta in SUPPORT_ROLE_LINKS.items():
                if sid not in self.nodes or sid in live:
                    continue
                support_seen = _reach([sid], allow_closed=False)
                for nid, info in support_seen.items():
                    if nid in live:
                        live[nid]["shared"] = True
                        continue
                    info["via"] = "support"
                    info["serves"] = meta["serves"]
                    info["support_reason"] = meta["reason"]
                    live[nid] = info

            candidates: dict[str, dict[str, Any]] = {}
            excluded: dict[str, dict[str, str]] = {}
            for nid in self.node_order:
                node = self.nodes.get(nid)
                if node is None or node.status != "OPEN":
                    continue
                info = live.get(nid)
                if info is not None and not info.get("closed"):
                    candidates[nid] = {
                        "path": info["path"],
                        "via": info["via"],
                        "serves": str(info.get("serves") or ""),
                        "support_reason": str(info.get("support_reason") or ""),
                        "shared": bool(info.get("shared")),
                    }
                elif nid in full:
                    excluded[nid] = {
                        "reason": "under-closed-branch",
                        "detail": "Weak kökünden yalnızca kapanmış bir dalın altından erişiliyor.",
                    }
                elif nid in strong:
                    excluded[nid] = {
                        "reason": "strong-only",
                        "detail": "Yalnızca Strong BSD kökünden erişiliyor; Weak yükümlülüğüne bağlı değil.",
                    }
                else:
                    excluded[nid] = {
                        "reason": "unknown-linkage",
                        "detail": "Weak veya Strong kökünden indirgeme bağlantısı bulunamadı.",
                    }

            return {
                "roots": weak_roots,
                "candidates": candidates,
                "excluded": excluded,
                "support_roles": {k: dict(v) for k, v in SUPPORT_ROLE_LINKS.items()},
            }

    def _module_is_relevant(self, node_id: str, module: str) -> bool:
        if not module:
            return False
        chain = self._ancestor_ids(node_id) | self._descendant_ids(node_id)
        for nid in chain:
            n = self.nodes.get(nid)
            if n is None:
                continue
            if module in (n.reduction_module, n.closed_by):
                return True
        return module in set(self.ancestor_reduction_modules(node_id))

    def compute_repeat_constraints(
        self,
        attempt_history: list[dict[str, Any]] | None,
        *,
        worker_focus: str = "",
        verified_modules: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Aynı hedef + aynı ispat gövdesi + aynı esas hata, hata sayısı hiç azalmadan üç ardışık
        tam matematiksel denemede tekrarladıysa o hedef için tekrar kısıtı üretir.

        Her iyileşmede, yöntem/hata/hedef ifadesi değişiminde ve yöntemi belirsiz denemede seri
        yeniden başlar. Sağlayıcı/ağ hataları matematiksel deneme sayılmaz ve seriyi bozmaz.
        Kısıt üretilmeden önce son geçerli serinin hedef özeti güncel düğüm ifadesine karşı
        doğrulanır; düğüm yoksa veya özet eşleşmiyorsa kısıt üretilmez.
        `verified_modules=None` (bilinmiyor) durumunda yanlış engelleme yapılmaz.
        """
        with self._lock:
            per_node: dict[str, list[dict[str, Any]]] = {}
            for entry in attempt_history or []:
                if not isinstance(entry, dict):
                    continue
                sig = entry.get("repeat_signature")
                nid = str(
                    (sig.get("node_id") if isinstance(sig, dict) else "") or entry.get("node_id") or ""
                )
                if not nid:
                    continue
                per_node.setdefault(nid, []).append(entry)

            constraints: dict[str, dict[str, Any]] = {}
            for nid, entries in per_node.items():
                run: list[dict[str, Any]] = []
                for entry in entries:
                    kind = _attempt_kind(entry, worker_focus=worker_focus)
                    if kind == "TRANSPARENT":
                        continue
                    if kind != "FULL":
                        run = []
                        continue
                    row = _series_row(entry)
                    if run and _same_series(run[-1], row):
                        run.append(row)
                    else:
                        run = [row]
                if len(run) < REPEAT_STREAK_LIMIT:
                    continue
                streak = run[-REPEAT_STREAK_LIMIT:]
                node = self.nodes.get(nid)
                if node is None:
                    continue
                if statement_digest(node.lean_type) != streak[-1]["statement_digest"]:
                    continue
                recorded = streak[-1]["verified_modules"]
                if verified_modules is None or not isinstance(recorded, list):
                    continue
                new_modules = sorted(set(verified_modules) - set(recorded))
                if any(self._module_is_relevant(nid, m) for m in new_modules):
                    continue
                constraints[nid] = {
                    "mode": streak[-1]["mode"],
                    "method": streak[-1]["method"],
                    "method_basis": "normalized_proof_body",
                    "essential_error": streak[-1]["essential_error"],
                    "statement_digest": streak[-1]["statement_digest"],
                    "error_count_first": streak[0]["error_count"],
                    "error_count_last": streak[-1]["error_count"],
                    "attempt_ids": [r["attempt_id"] for r in streak],
                    "worker_focus": worker_focus,
                }
            return constraints

    def select_targets(
        self,
        count: int = 1,
        *,
        weak_bsd_only: bool = True,
        higher_rank_focus: bool = False,
        classical_only: bool = False,
        attempt_history: list[dict[str, Any]] | None = None,
        worker_focus: str = "",
        verified_modules: list[str] | None = None,
    ) -> dict[str, Any]:
        """Hedef seçimi + kararın kanıtı (seçim gerekçesi, Weak yolu/destek rolü, ertelenen tekrar)."""
        with self._lock:
            with self._dag_lock():
                self.reload()
            scope = self.weak_scope() if weak_bsd_only else None
            constraints = self.compute_repeat_constraints(
                attempt_history,
                worker_focus=worker_focus,
                verified_modules=verified_modules,
            )
            report: dict[str, Any] = {
                "status": "",
                "weak_scope": scope,
                "repeat_constraints": constraints,
                "excluded": {},
                "eligible": [],
                "chosen": [],
                "deferred_repeat": [],
                "rationale": {},
            }

            opens = [n for n in self.nodes.values() if n.status == "OPEN"]
            if not opens:
                report["status"] = "NO_OPEN_NODES"
                return {"nodes": [], "report": report}

            if classical_only:
                opens = [n for n in opens if _is_classical_known_node(n)]
            if scope is not None:
                allowed = set(scope["candidates"])
                for n in opens:
                    if n.node_id not in allowed:
                        report["excluded"][n.node_id] = scope["excluded"].get(
                            n.node_id, {"reason": "unknown-linkage", "detail": ""}
                        )
                opens = [n for n in opens if n.node_id in allowed]
            if not opens:
                report["status"] = "NO_ELIGIBLE_TARGET"
                return {"nodes": [], "report": report}

            if higher_rank_focus:
                # Sabitleme yalnızca uygun aday kümesinde sıralamayı etkiler; uygunluğu genişletmez.
                for n in opens:
                    if _is_classical_known_node(n):
                        report["excluded"].setdefault(n.node_id, {
                            "reason": "classical-node",
                            "detail": "Yüksek rank işçisine klasik yardımcı hedef verilmez; sabitleme uygunluk kümesini genişletmez.",
                        })
                non_classical = [n for n in opens if not _is_classical_known_node(n)]
                if not non_classical:
                    report["status"] = "NO_ELIGIBLE_TARGET"
                    return {"nodes": [], "report": report}
                opens = non_classical

            mw = self.nodes.get("SEED_MORDELL_WEIL_FINITE")
            mw_open = mw is not None and mw.status != "CLOSED"
            at_leaf_cap = self.count_open_dynamic_leaves() >= MAX_OPEN_DYNAMIC_LEAVES

            def _sort_key(n: BsdNode) -> tuple[Any, ...]:
                is_strong_blocked = 1 if (n.node_id == "ROOT_STRONG_BSD" and mw_open and not n.pinned) else 0
                is_closable_algebra = (
                    0
                    if (
                        ("(M : Type)" in n.lean_type or bool(re.search(r"\bAddCommGroup\s+[A-Za-z_]", n.lean_type)))
                        and n.failed_attempts < 2
                    )
                    else 1
                )
                is_micro_closable = (
                    0 if (higher_rank_focus and _is_micro_closable_node(n) and n.failed_attempts < 3) else 1
                )
                has_good_draft = 0 if (
                    isinstance(n.best_partial_draft, dict)
                    and int(n.best_partial_draft.get("error_count", 99) or 99) <= 3
                ) else 1
                repeat_deferred = 1 if n.node_id in constraints else 0
                if higher_rank_focus:
                    return (
                        repeat_deferred,
                        0 if n.pinned else 1,
                        is_strong_blocked,
                        is_micro_closable,
                        n.attempts,
                        has_good_draft,
                        -n.depth if at_leaf_cap else n.depth,
                        n.created_at,
                    )
                if at_leaf_cap:
                    return (
                        repeat_deferred,
                        0 if n.pinned else 1,
                        is_strong_blocked,
                        is_closable_algebra,
                        n.attempts,
                        has_good_draft,
                        -n.depth,
                        n.created_at,
                    )
                return (
                    repeat_deferred,
                    0 if n.pinned else 1,
                    is_strong_blocked,
                    n.attempts,
                    is_closable_algebra,
                    has_good_draft,
                    n.depth,
                    n.created_at,
                )

            opens.sort(key=_sort_key)
            chosen = opens[: max(1, int(count))]
            report["eligible"] = [n.node_id for n in opens]
            report["chosen"] = [n.node_id for n in chosen]
            report["status"] = "SELECTED"
            for n in chosen:
                info = (scope or {}).get("candidates", {}).get(n.node_id, {}) if scope else {}
                path_txt = " > ".join(info.get("path") or []) or n.node_id
                via = str(info.get("via") or "")
                if via == "support":
                    route = f"destek rolü ({info.get('serves')}): {info.get('support_reason')}"
                elif scope is not None:
                    route = f"Weak yolu: {path_txt}"
                else:
                    route = "kapsam filtresi yok"
                reason_bits = [route]
                if n.pinned:
                    reason_bits.append("sabitlenmiş")
                if n.node_id in constraints:
                    c = constraints[n.node_id]
                    reason_bits.append(
                        f"tekrar kısıtı aktif (mod={c['mode']}, "
                        f"yöntem={c['method']} [{c['method_basis']}], "
                        f"hata={c['essential_error'][:80]})"
                    )
                reason_bits.append(f"attempts={n.attempts}, depth={n.depth}")
                report["rationale"][n.node_id] = "; ".join(reason_bits)
            chosen_ids = {n.node_id for n in chosen}
            report["deferred_repeat"] = [
                {"node_id": n.node_id, **constraints[n.node_id]}
                for n in opens
                if n.node_id in constraints and n.node_id not in chosen_ids
            ]
            return {
                "nodes": [BsdNode.from_dict(n.to_dict()) for n in chosen],
                "report": report,
            }

    def acquire_open_nodes(
        self,
        count: int = 1,
        *,
        weak_bsd_only: bool = True,
        higher_rank_focus: bool = False,
        classical_only: bool = False,
        attempt_history: list[dict[str, Any]] | None = None,
        worker_focus: str = "",
        verified_modules: list[str] | None = None,
    ) -> list[BsdNode]:
        """Açık düğümleri kalıcı kilit olmadan seçer.

        `weak_bsd_only=True` iken aday kümesi iki Weak kökünden indirgeme bağlantılarıyla
        erişilen açık düğümlerdir (bkz. `weak_scope`); yalnız Strong'a ait hedefler sabitlenmiş
        olsa bile seçilmez. Tekrar kısıtı olan hedefler, başka uygun aday varsa ertelenir.
        Sıralama kuralları eşit öncelikli adaylarda korunur.
        """
        return self.select_targets(
            count,
            weak_bsd_only=weak_bsd_only,
            higher_rank_focus=higher_rank_focus,
            classical_only=classical_only,
            attempt_history=attempt_history,
            worker_focus=worker_focus,
            verified_modules=verified_modules,
        )["nodes"]

    # ------------------------------------------------ user controls (Web UI)
    def pin_node(self, node_id: str, pinned: bool) -> BsdNode | None:
        with self._lock:
            with self._dag_lock():
                self.reload()
                n = self.nodes.get(node_id)
                if n is None:
                    return None
                n.pinned = bool(pinned)
                self.save(preserve_external_user_fields=False)
                return BsdNode.from_dict(n.to_dict())

    def set_human_hint(self, node_id: str, hint: str) -> BsdNode | None:
        with self._lock:
            with self._dag_lock():
                self.reload()
                n = self.nodes.get(node_id)
                if n is None:
                    return None
                n.human_hint = (hint or "").strip()[:2000]
                self.save(preserve_external_user_fields=False)
                return BsdNode.from_dict(n.to_dict())

    # ------------------------------------------------ journal & status updates
    def journal(self, message: str, path: Path | None = None) -> None:
        p = path if path is not None else self.path.parent / "defter.md"
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().isoformat(timespec="seconds")
            with p.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {message}\n")
        except OSError:
            pass

    def note_failure(self, node_id: str, rejection_code: str) -> None:
        with self._lock:
            with self._dag_lock():
                self.reload()
                n = self.nodes.get(node_id)
                if n is None or n.status != "OPEN":
                    return
                n.attempts += 1
                n.failed_attempts += 1
                n.last_rejection = rejection_code
                self.save()

    def record_failed_attempt(
        self,
        node_id: str,
        *,
        lean_code: str,
        diagnostics: str,
        stage: str,
        rejection_code: str,
        attempt_id: str,
    ) -> None:
        with self._lock:
            with self._dag_lock():
                self.reload()
                node = self.nodes.get(node_id)
                if node is None or node.status != "OPEN":
                    return
                node.attempts += 1
                node.failed_attempts += 1
                node.last_rejection = rejection_code

                if stage in ("GATE_3_LAKE_BUILD", "GATE_4_KERNEL_LOCK", "GATE_4_5_ANTI_VACUITY") and lean_code.strip():
                    err_cnt = _count_lean_errors(diagnostics)
                    prev = node.best_partial_draft or {}
                    prev_errs = int(prev.get("error_count", 10**6) or 10**6)
                    if not prev or err_cnt <= prev_errs:
                        node.best_partial_draft = {
                            "attempt_id": attempt_id,
                            "stage": stage,
                            "error_count": err_cnt,
                            "lean_code": lean_code.strip()[:12000],
                            "diagnostics": diagnostics.strip()[:2500],
                            "updated_at": time.time(),
                        }
                        node.stale_failures = 0 if err_cnt < prev_errs else (node.stale_failures + 1)
                    else:
                        node.stale_failures += 1
                else:
                    node.stale_failures += 1

                if node.stale_failures >= MAX_STALE_DRAFT_FAILURES:
                    node.best_partial_draft = None
                    node.stale_failures = 0
                self.save()

    def mark_reduced(
        self,
        parent_id: str,
        *,
        reduction_theorem: str,
        reduction_module: str,
        subgoals: list[dict[str, str]],
    ) -> list[BsdNode]:
        with self._lock:
            with self._dag_lock():
                self.reload()
                parent = self.nodes[parent_id]
                parent.status = "REDUCED"
                parent.reduction_theorem = reduction_theorem
                parent.reduction_module = reduction_module
                parent.reduction_premises = [str(sg.get("lean_type") or "").strip() for sg in subgoals]
                parent.best_partial_draft = None
                parent.attempts += 1
                parent.child_ids = []
                created: list[BsdNode] = []
                now = time.time()
                ancestors = self._ancestor_ids(parent_id)
                status_rank = {"CLOSED": 0, "REDUCED": 1, "OPEN": 2}
                existing_by_type: dict[str, BsdNode] = {}
                for cand in sorted(
                    self.nodes.values(),
                    key=lambda x: (status_rank.get(x.status, 9), x.depth, x.created_at),
                ):
                    if cand.node_id in ancestors:
                        continue
                    nt = _norm_lean_type(cand.lean_type)
                    if nt and nt not in existing_by_type:
                        existing_by_type[nt] = cand

                for idx, sg in enumerate(subgoals, 1):
                    sg_type = str(sg["lean_type"]).strip()
                    norm_sg = _norm_lean_type(sg_type)
                    reused = existing_by_type.get(norm_sg)
                    if reused is not None and reused.node_id not in parent.child_ids:
                        parent.child_ids.append(reused.node_id)
                        reused.notes.append(f"Linked as shared DAG child of `{parent_id}` via `{reduction_theorem}`.")
                        continue
                    slug = _slug_id(sg.get("id") or sg.get("title") or f"S{idx}", 14)
                    base_cid = f"{parent_id}_{slug}"
                    cid = base_cid
                    suffix = 2
                    while cid in self.nodes:
                        cid = f"{base_cid}_{suffix}"
                        suffix += 1
                    child = BsdNode(
                        node_id=cid,
                        title=str(sg.get("title") or f"Subgoal {idx}/{len(subgoals)} of {parent_id}").strip(),
                        lean_type=sg_type,
                        status="OPEN",
                        depth=parent.depth + 1,
                        parent_id=parent_id,
                        notes=[f"Spawned via verified reduction `{reduction_theorem}` ({reduction_module})."],
                        created_at=now + idx * 0.001,
                    )
                    self.nodes[cid] = child
                    self.node_order.append(cid)
                    parent.child_ids.append(cid)
                    existing_by_type[norm_sg] = child
                    created.append(BsdNode.from_dict(child.to_dict()))
                self.save()
                return created

    def mark_closed(self, node_id: str, promoted_module: str, chosen_theorem: str = "") -> None:
        with self._lock:
            with self._dag_lock():
                self.reload()
                n = self.nodes[node_id]
                n.status = "CLOSED"
                n.closed_by = promoted_module
                n.closed_theorem = chosen_theorem
                n.closed_at = time.time()
                n.attempts += 1
                n.failed_attempts = 0
                n.stale_failures = 0
                n.best_partial_draft = None
                n.pinned = False
                self.save()

    # ------------------------------------------------ kernel modus ponens
    def propagate(self, wall: BSDKernelSubmissionWall) -> list[WallSubmissionResult]:
        """Tüm kardeş çocukları CLOSED olan her REDUCED ebeveyni Lean kernel ile otomatik kapatır."""
        results: list[WallSubmissionResult] = []
        changed = True
        while changed:
            changed = False
            with self._lock:
                reduced_candidates = [
                    BsdNode.from_dict(n.to_dict())
                    for n in self.nodes.values()
                    if n.status == "REDUCED" and n.child_ids and n.reduction_theorem
                ]
                direct_weak = self.nodes.get("ROOT_WEAK_BSD_DIRECT")
                root_weak = self.nodes.get("ROOT_WEAK_BSD")
                direct_bridge_ready = (
                    direct_weak is not None
                    and direct_weak.status == "CLOSED"
                    and bool(direct_weak.closed_theorem)
                    and root_weak is not None
                    and root_weak.status != "CLOSED"
                )
                direct_weak_thm = direct_weak.closed_theorem if direct_weak else ""

            if direct_bridge_ready and root_weak is not None:
                ns_name = "BSD.Verified.AutoMP_ROOT_WEAK_BSD_DIRECT"
                lean_src = (
                    "import Statement\n"
                    "import BSD\n\n"
                    f"namespace {ns_name}\n\n"
                    "theorem auto_mp_root_weak_bsd : (_root_.Statement.WeakBSDAll) :=\n"
                    f"  _root_.{direct_weak_thm}\n\n"
                    f"end {ns_name}\n"
                )
                res = wall.submit_dag_direct_close(
                    lean_src,
                    node_id="ROOT_WEAK_BSD",
                    node_type_expr="_root_.Statement.WeakBSDAll",
                    challenge_target="weakBSD",
                    millennium_halt=True,
                    target_theorem_name=f"{ns_name}.auto_mp_root_weak_bsd",
                    stem_hint="AutoMP_ROOT_WEAK_BSD",
                )
                if res.accepted:
                    self.mark_closed("ROOT_WEAK_BSD", res.promoted_module, res.chosen_theorem)
                    self.journal(f"KERNEL-MP: ROOT_WEAK_BSD kapandi (via {direct_weak_thm})")
                    results.append(res)
                    changed = True
                    continue
                else:
                    self.journal(
                        f"KERNEL-MP UYARI: ROOT_WEAK_BSD direct bridge reddedildi "
                        f"[{res.stage_reached}/{res.rejection_code}]: {(res.rejection_detail or '')[:240]}"
                    )

            for parent in reduced_candidates:
                with self._lock:
                    kids = [self.nodes.get(cid) for cid in parent.child_ids]
                    if any(k is None or k.status != "CLOSED" or not k.closed_theorem for k in kids):
                        continue
                    child_args = [f"(_root_.{k.closed_theorem})" for k in kids if k is not None]

                safe_pid = re.sub(r"[^A-Za-z0-9_]", "_", parent.node_id)
                thm_short = f"auto_mp_{safe_pid.lower()}"
                ns_name = f"BSD.Verified.AutoMP_{safe_pid}"
                lean_src = (
                    "import Statement\n"
                    "import BSD\n\n"
                    f"namespace {ns_name}\n\n"
                    f"theorem {thm_short} : ({parent.lean_type}) :=\n"
                    f"  _root_.{parent.reduction_theorem} {' '.join(child_args)}\n\n"
                    f"end {ns_name}\n"
                )
                res = wall.submit_dag_direct_close(
                    lean_src,
                    node_id=parent.node_id,
                    node_type_expr=parent.lean_type,
                    challenge_target=parent.challenge_target,
                    millennium_halt=parent.millennium_halt,
                    target_theorem_name=f"{ns_name}.{thm_short}",
                    stem_hint=f"AutoMP_{safe_pid}",
                )
                if res.accepted:
                    self.mark_closed(parent.node_id, res.promoted_module, res.chosen_theorem)
                    self.journal(f"KERNEL-MP: {parent.node_id} kapandi (via {parent.reduction_theorem})")
                    results.append(res)
                    changed = True
                    break
                else:
                    self.journal(
                        f"KERNEL-MP UYARI: {parent.node_id} otomatik kapatma reddedildi "
                        f"[{res.stage_reached}/{res.rejection_code}]: {(res.rejection_detail or '')[:240]}"
                    )
        return results

    def build_dag_status_summary(self, focus_node_id: str = "") -> str:
        """DAG durum ozeti.

        `focus_node_id` verilirse ODAKLI ozet uretir: odak dugum, atasi ve
        kardesleri TAM ifadeleriyle; diger dugumler yalnizca ID + durum ile
        listelenir. Prompt token maliyetini dusururken model calisma baglamini
        (hangi hedefler var, hangi adimda) kaybetmez.
        """
        with self._lock:
            focus_ids: set[str] = set()
            if focus_node_id:
                focus_ids.add(focus_node_id)
                cur = self.nodes.get(focus_node_id)
                seen_chain: set[str] = set()
                while cur is not None and cur.node_id not in seen_chain:
                    seen_chain.add(cur.node_id)
                    focus_ids.add(cur.node_id)
                    pid = str(cur.parent_id or "")
                    cur = self.nodes.get(pid) if pid else None
                fn = self.nodes.get(focus_node_id)
                if fn is not None:
                    focus_ids.update(str(c) for c in (fn.child_ids or []))
                    if fn.parent_id:
                        parent = self.nodes.get(str(fn.parent_id))
                        if parent is not None:
                            focus_ids.update(str(c) for c in (parent.child_ids or []))

            lines: list[str] = []
            counts = self.counts()
            if focus_ids:
                lines.append(
                    f"(DAG: open={counts.get('open', 0)} reduced={counts.get('reduced', 0)} "
                    f"closed={counts.get('closed', 0)} total={counts.get('total', 0)})"
                )
            for nid in self.node_order:
                n = self.nodes.get(nid)
                if n is None:
                    continue
                focused = (not focus_ids) or (nid in focus_ids)
                if n.status == "CLOSED":
                    extra = f" | CLOSED by `_root_.{n.closed_theorem}` (`{n.closed_by}`)"
                elif n.status == "REDUCED":
                    extra = f" | REDUCED via `_root_.{n.reduction_theorem}` -> children={n.child_ids}"
                else:
                    pin_tag = " [PINNED]" if n.pinned else ""
                    extra = f" | depth={n.depth}, attempts={n.attempts}{pin_tag}"
                if focused:
                    lines.append(f"- [{n.status}] `{n.node_id}`: `{n.lean_type}`{extra}")
                else:
                    lines.append(f"- [{n.status}] `{n.node_id}`{extra}")
            return "\n".join(lines)

    def prune_reduction(self, parent_id: str, reason: str = "") -> list[str]:
        """Removes all descendant subgoals spawned under `parent_id` and reopens `parent_id` as OPEN."""
        with self._lock:
            with self._dag_lock():
                self.reload()
                parent = self.nodes.get(parent_id)
                if parent is None:
                    return []

                descendants: list[str] = []
                seen: set[str] = {parent_id}
                queue: list[str] = list(parent.child_ids or [])
                # Only delete nodes actually owned (spawned) under `parent_id`, NEVER shared pre-existing nodes!
                while queue:
                    cid = queue.pop(0)
                    if cid in seen:
                        continue
                    cn = self.nodes.get(cid)
                    if cn is None or cn.parent_id not in seen:
                        continue
                    seen.add(cid)
                    descendants.append(cid)
                    for gc in cn.child_ids or []:
                        if gc not in seen:
                            queue.append(gc)
                    for cand in self.nodes.values():
                        if cand.parent_id in seen and cand.node_id not in seen:
                            queue.append(cand.node_id)

                removed: list[str] = []
                for did in descendants:
                    if did in self.nodes:
                        del self.nodes[did]
                        removed.append(did)

                if removed:
                    rem_set = set(removed)
                    self.node_order = [nid for nid in self.node_order if nid not in rem_set]
                    for nd in self.nodes.values():
                        if nd.child_ids:
                            nd.child_ids = [c for c in nd.child_ids if c not in rem_set]

                parent.status = "OPEN"
                parent.child_ids = []
                parent.reduction_theorem = ""
                parent.reduction_module = ""
                parent.reduction_premises = []
                parent.best_partial_draft = None
                if reason.strip():
                    parent.notes.append(f"PRUNED: {reason.strip()}")
                self.save(preserve_external_user_fields=False)
                self.journal(
                    f"DAG_PRUNE {parent_id}: {len(removed)} alt dugum temizlendi ({removed}); dugum tekrar OPEN."
                    + (f" Sebep: {reason.strip()}" if reason.strip() else "")
                )
                return removed
