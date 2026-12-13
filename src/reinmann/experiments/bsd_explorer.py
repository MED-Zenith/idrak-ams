"""
src/reinmann/experiments/bsd_explorer.py — Zero-Escape Multi-Turn BSD Autonomous Researcher.

P vs NP'de görülen iki uç başarısızlık modunu birlikte çözer:
  1. Başıboş kolay-lemma çiftçiliği → Gate 4 + Gate 4.5 (Anti-Vacuity/TautProbe/FalsifyProbe)
     ile 100% engellenir.
  2. Tembellik / "açık problem, kanıtlanamaz" diye pes etme / kalıcı BEKLEME kilidi →
     Anti-Surrender algılayıcısı, çok turlu Lean derleyici geri-bildirim döngüsü,
     Python/SymPy deney defteri, Alpöge–Claude RH/GRH bilgi tabanı ve canlı kullanıcı
     dosya yüklemeleri ile ortadan kaldırılır.

Her turda ajanın tam düşüncesi, RH/GRH köprüsü, kullandığı kullanıcı belgeleri, Lean kodu,
derleyici çıktısı ve modeli `latest_activity.json` + `research_journal.jsonl` dosyalarına
anlık kaydedilir (Web arayüzü "En son ne demiş?" paneli bunları canlı gösterir).
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from reinmann.core.response import split_think
from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
from reinmann.experiments.bsd_kernel_engine import BSDKernelSubmissionWall
from reinmann.experiments.bsd_literature_scout import BSDLiteratureScout
from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch
from reinmann.experiments.bsd_proof_dag import (
    MATHEMATICAL_VERIFICATION_STAGES,
    BSDProofDAG,
    BsdNode,
    diagnose_first_lean_error,
    normalize_first_lean_error,
    proof_body_fingerprint,
    statement_digest,
)
from reinmann.experiments.p_vs_np_v6_kernel_engine import (
    WallSubmissionResult,
    _extract_tagged_block,
    _strip_comments_and_strings,
    run_python_scratchpad,
)
from reinmann.knowledge.bsd_knowledge import BSDKnowledgeStore, get_bsd_knowledge_store
from reinmann.llm.base import Request
from reinmann.verify.process_guard import atomic_write_text_safe


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _extract_full_body(ex: Any) -> str:
    """Returns the full non-thinking model response body.

    CRITICAL: `core.response.extract()` strips everything outside a ```json``` fence
    into `ex.cleaned` (`ex.content`), which would discard `[IDEA]`, `[MODE]`, and
    the ```lean``` proof block whenever `[SUBGOALS]` contains a ```json``` block!
    Using `split_think(ex.raw)` preserves the entire structured response.
    """
    raw = (getattr(ex, "raw", "") or "").strip()
    if raw:
        _thinking, body, _has_think = split_think(raw)
        body = (body or "").strip()
        if body:
            return body
        return raw
    return (getattr(ex, "content", "") or "").strip()


def _extract_field(raw: str, tag: str, max_chars: int = 1800) -> str:
    pat = (
        rf"\[{re.escape(tag)}\]\s*:\s*"
        r"([\s\S]*?)(?=\n\s*\[[A-Z0-9_]+\]\s*:|\n\s*```|\Z)"
    )
    m = re.search(pat, raw or "", flags=re.IGNORECASE)
    if not m:
        return ""
    return m.group(1).strip()[:max_chars]


def _extract_mode(raw: str) -> str:
    m = re.search(r"\[MODE\]\s*:\s*([A-Za-z_]+)", raw or "", flags=re.IGNORECASE)
    if not m:
        return "DIRECT_CLOSE"
    val = m.group(1).strip().upper()
    return "VERIFIED_REDUCTION" if val == "VERIFIED_REDUCTION" else "DIRECT_CLOSE"


def _extract_subgoals(raw: str) -> list[dict[str, str]]:
    """Parses `[SUBGOALS]` JSON array safely even when `lean_type` contains `[E.IsElliptic]` brackets."""
    text = raw or ""
    candidates: list[str] = []

    # 1. Prefer fenced ```json ... ``` block right after [SUBGOALS]:
    m_fence = re.search(
        r"\[SUBGOALS\]\s*:\s*```(?:json)?\s*\n([\s\S]*?)```",
        text,
        flags=re.IGNORECASE,
    )
    if m_fence:
        candidates.append(m_fence.group(1).strip())

    # 2. Any ```json ... ``` block containing a JSON array
    for mf in re.finditer(r"```json\s*\n([\s\S]*?)```", text, flags=re.IGNORECASE):
        body = mf.group(1).strip()
        if body.startswith("["):
            candidates.append(body)

    # 3. Balanced JSON array decoder starting after [SUBGOALS]: (handles `[E.IsElliptic]` inside strings)
    m_hdr = re.search(r"\[SUBGOALS\]\s*:", text, flags=re.IGNORECASE)
    if m_hdr:
        bracket_pos = text.find("[", m_hdr.end())
        if bracket_pos != -1:
            try:
                parsed_obj, _end = json.JSONDecoder().raw_decode(text, bracket_pos)
                if isinstance(parsed_obj, list):
                    candidates.insert(0, json.dumps(parsed_obj))
            except Exception:
                pass

    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except Exception:
            continue
        if isinstance(parsed, list):
            clean: list[dict[str, str]] = []
            for idx, item in enumerate(parsed):
                if isinstance(item, dict) and str(item.get("lean_type") or "").strip():
                    clean.append({
                        "id": str(item.get("id") or f"S{idx + 1}").strip(),
                        "title": str(item.get("title") or f"Subgoal {idx + 1}").strip(),
                        "lean_type": str(item["lean_type"]).strip(),
                    })
            if clean:
                return clean
    return []


def _extract_lean_block(raw: str) -> str:
    """Extracts the primary Lean 4 proof block, preferring the block after `[LEAN4_PROOF]:`
    so inline Lean snippets in `[IDEA]` or `[RH_GRH_BRIDGE]` never shadow the real proof.

    TRUNCATION TOLERANSI: cikti tavanina takilip kapanis fence'i hic gelmemisse
    (kapanis ``` olmadan kesilmis Lean modulu) blogu YINE DE aliriz. Lean
    "unexpected end of file" der, model bir sonraki turda tamamlar. Eski
    davranista bu bloklar tamamen ATILIYORDU ve tur "NO_LEAN_BLOCK" sayiliyordu;
    olcumde 22 bos turun 22'si de >=7500 token (tavan) idi.
    """
    text = raw or ""
    m_hdr = re.search(r"\[LEAN4_PROOF\]\s*:", text, flags=re.IGNORECASE)
    if m_hdr:
        tail = text[m_hdr.end():]
        m_after = re.search(r"```(?:lean4?)\s*\n([\s\S]*?)```", tail, flags=re.IGNORECASE)
        if m_after and m_after.group(1).strip():
            return m_after.group(1).strip()
        # FENCE YOK: `[LEAN4_PROOF]:` basligindan sonraki HAM kod yeterlidir.
        # OLÇUM: 22 "bos tur"un tamami bu yuzden bos degildi — model kaniti yazmis,
        # sadece ```lean isaretini atlamisti (gemini-2.5-flash bunu rutin yapiyor).
        opened = _open_lean_tail(tail)
        if opened:
            return opened
        headed = _lean_after_header(tail)
        if headed:
            return headed

    blocks = [
        m.group(1).strip()
        for m in re.finditer(r"```(?:lean4?)\s*\n([\s\S]*?)```", text, flags=re.IGNORECASE)
        if m.group(1).strip()
    ]
    if blocks:
        decl_blocks = [b for b in blocks if re.search(r"\b(?:theorem|lemma)\b", b)]
        if decl_blocks:
            return max(decl_blocks, key=len)
        return max(blocks, key=len)
    # Kapanis fence'i yok: ACIK son Lean blogunu al (tavan kirpilmasi toleransi)
    opened = _open_lean_tail(text)
    if opened:
        return opened
    # Fence'siz ama GERCEK Lean modulu: `import Statement`/`import BSD` ile
    # baslayip `end <namespace>` ile biten govdeyi al.
    m_imp = re.search(r"^\s*import\s+(?:Statement|BSD)\b", text, flags=re.MULTILINE)
    if m_imp:
        cand = text[m_imp.start():]
        m_end = re.search(r"^\s*end\s+[A-Za-z0-9_.']+\s*$", cand, flags=re.MULTILINE)
        if m_end:
            cand = cand[: m_end.end()]
        if re.search(r"\b(?:theorem|lemma)\b", cand):
            return cand.strip()
    return _extract_tagged_block(text, "lean")


def _open_lean_tail(text: str) -> str:
    """Kapanmamis ```lean blogunun govdesini dondurur (yoksa bos string)."""
    if not text:
        return ""
    opens = list(re.finditer(r"```(?:lean4?)\s*\n", text, flags=re.IGNORECASE))
    if not opens:
        return ""
    tail = text[opens[-1].end():]
    tail = re.sub(r"```\s*$", "", tail).rstrip()
    if not tail.strip():
        return ""
    if not re.search(r"\b(?:theorem|lemma|def|example)\b", tail):
        return ""
    return tail.strip()


def _lean_after_header(text: str) -> str:
    """`[LEAN4_PROOF]:` basligindan sonraki fence'siz Lean kodunu cozeer.

    Model cogu zaman yalnizca BASLIGI takip eder ve ```lean isaretini atlar.
    Kanit `end <namespace>` satirinda biter; varsa oraya kadar kesiyoruz, yoksa
    metnin sonuna kadar aliyoruz.
    """
    if not text:
        return ""
    body = text.strip()
    # bastaki/ sondaki yarim fence'leri temizle
    body = re.sub(r"^\s*```(?:lean4?)?\s*\n", "", body)
    body = re.sub(r"\n```\s*$", "", body).rstrip()
    if not body.strip():
        return ""
    if not re.search(r"\b(?:theorem|lemma|def|example)\b", body):
        return ""
    m_end = re.search(r"^\s*end\s+[A-Za-z0-9_.']+\s*$", body, flags=re.MULTILINE)
    if m_end:
        body = body[: m_end.end()]
    return body.strip()


def _format_focused_lean_error(lean_code: str, diag: str) -> str:
    if not lean_code or not diag:
        return (diag or "")[:2500]
    code_lines = lean_code.splitlines()
    matches = re.findall(r":(\d+):\d+:\s*error(?:\([^)]*\))?:", diag)
    snippets: list[str] = []
    seen_lines: set[int] = set()
    for m in matches[:4]:
        ln = int(m)
        if ln in seen_lines or ln < 1 or ln > len(code_lines):
            continue
        seen_lines.add(ln)
        lo = max(1, ln - 4)
        hi = min(len(code_lines), ln + 4)
        block = [f"{i:4d}{' >' if i == ln else '  '} | {code_lines[i - 1]}" for i in range(lo, hi + 1)]
        snippets.append(f"--- Error context around line {ln} ---\n" + "\n".join(block))
    if not snippets:
        return diag[:2500]
    return "\n\n".join(snippets) + "\n\n=== COMPILER DIAGNOSTICS ===\n" + diag[:1800]


def _extract_identifier_names(lean_code: str) -> list[str]:
    """Lean kodundaki aday bildirim isimlerini (nokta/alt çizgi içeren) çıkarır."""
    if not lean_code:
        return []
    import re as _re

    found: list[str] = []
    for m in _re.finditer(r"\b([A-Za-z][A-Za-z0-9_']*(?:\.[A-Za-z][A-Za-z0-9_']*)*)\b", lean_code):
        name = m.group(1)
        if "." in name or "_" in name:
            if name not in found:
                found.append(name)
    return found


def _count_reused_mathlib_lemmas(lean_code: str) -> list[str]:
    """List Mathlib/library declarations that the submitted Lean code actually uses.

    Bu, motorun asil olcumu icindir: terfi sayisi tek basina anlamli degildir.
    Anlamli olan, motorun Mathlib'de HAZIR olan bir sonucu YENIDEN KULLANMASI
    (yeni bir sey uydurmak yerine) veya gercekten yeni matematik uretmesi.

    NOT: Bu isim listesi AD TEKNIK olarak bir sinyaldir; gercek dogrulama
    `_classify_reused_declarations` ile yapilir (indeks dogrulamalı).
    """
    return _extract_identifier_names(lean_code)


def _classify_reused_declarations(lean_code: str, searcher: Any = None) -> dict[str, list[str]]:
    """Kullanilan bildirimleri KAYNAĞA GÖRE siniflandırır (indeks doğrulamalı).

    Döner: {"mathlib": [...], "formal_conjectures": [...], "local_verified": [...],
            "unknown": [...]}

    "mathlib" listesi boşsa motor var olan hazır matematiği kullanmamış demektir;
    bu, terfi sayısından daha anlamlı bir ölçüttür.
    """
    names = _extract_identifier_names(lean_code)
    buckets: dict[str, list[str]] = {
        "mathlib": [],
        "formal_conjectures": [],
        "local_verified": [],
        "unknown": [],
    }
    if not names:
        return buckets

    confirmed: dict[str, dict[str, Any]] = {}
    if searcher is not None:
        try:
            confirmed = searcher.lookup_decl_names(names)
        except Exception:  # noqa: BLE001
            confirmed = {}

    for name in names:
        hit = confirmed.get(name)
        if hit is None:
            short = name.rsplit(".", 1)[-1]
            hit = confirmed.get(short)
        if hit is not None:
            source = str(hit.get("source") or "")
            module = str(hit.get("module") or "")
            if source == "mathlib" or module.startswith("Mathlib"):
                buckets["mathlib"].append(name)
            elif source in ("formal_conjectures", "fc_mathlib") or module.startswith("FormalConjectures"):
                buckets["formal_conjectures"].append(name)
            elif module.startswith("BSD.Verified") or module.startswith("BSD."):
                buckets["local_verified"].append(name)
            else:
                buckets["unknown"].append(name)
        elif name.startswith("BSD.") or name.startswith("Statement.") or name.startswith("Challenge."):
            buckets["local_verified"].append(name)
        else:
            buckets["unknown"].append(name)
    return buckets


def _count_lean_errors(diag: str) -> int:
    if not diag or not diag.strip():
        return 0
    cnt = len(re.findall(r":\s*error(?:\([^)]*\))?:", diag))
    return cnt if cnt > 0 else 1


_UNKNOWN_IDENT_RE = re.compile(
    r"Unknown (?:constant|identifier)\s+[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?",
    flags=re.IGNORECASE,
)


def _extract_unknown_identifiers(diag: str) -> list[str]:
    """Lean 'unknown identifier' hatalarindaki uydurulmus API adlarini cikarir."""
    if not diag:
        return []
    out: list[str] = []
    for m in _UNKNOWN_IDENT_RE.finditer(diag):
        name = m.group(1)
        if name and name not in out:
            out.append(name)
    return out


def _diagnose_submission(wall_res: Any, lean_code: str) -> dict[str, Any]:
    """Tek bir duvar sonucundan yapılandırılmış tanı üretir.

    Matematiksel doğrulama aşamalarında ilk esas Lean hatası ayrıştırılır; diğer aşamalarda
    hiçbir matematiksel tanı uydurulmaz ve sınıf yalnızca aşama/red kodundan gelir.
    """
    stage = str(getattr(wall_res, "stage_reached", "") or "")
    code = str(getattr(wall_res, "rejection_code", "") or "")
    detail = str(getattr(wall_res, "rejection_detail", "") or getattr(wall_res, "lean_output", "") or "")
    if stage in MATHEMATICAL_VERIFICATION_STAGES:
        diag = diagnose_first_lean_error(detail, lean_code=lean_code)
        diag["stage"] = stage
        diag["rejection_code"] = code
        return diag

    upper_code = code.upper()
    if "TIMEOUT" in upper_code:
        cls = "TIMEOUT"
    elif stage == "GATE_2_STATIC_SCAN" or upper_code.startswith("GATE2"):
        cls = "STATIC_REJECTION"
    elif "LAKE" in upper_code:
        cls = "ENVIRONMENT"
    elif stage in ("NO_LEAN_SUBMISSION", "MODEL_ERROR") or upper_code in (
        "NO_LEAN_BLOCK",
        "MODEL_EXCEPTION",
        "MODEL_REFUSED",
        "SURRENDER_REJECTED",
    ):
        cls = "PROVIDER_OR_SUBMISSION_ERROR"
    else:
        cls = "NON_MATHEMATICAL_STAGE"
    return {
        "class": cls,
        "severity": "",
        "location": {},
        "message": "",
        "missing_name": "",
        "given_type": "",
        "expected_type": "",
        "offending_expr": "",
        "application": "",
        "open_goal": "",
        "failing_tactic": "",
        "local_hypotheses": [],
        "nearby_lines": "",
        "error_count": 0,
        "non_mathematical_signals": [cls],
        "action": "Not a mathematical failure — no mathematical diagnosis is recorded for this stage.",
        "missing_fields": [],
        "block": "",
        "stage": stage,
        "rejection_code": code,
    }


def _diagnosis_key(diag: dict[str, Any]) -> str:
    loc = diag.get("location") or {}
    return "|".join([
        str(diag.get("class", "")),
        str(diag.get("message", "")),
        str(loc.get("line", "")),
        str(loc.get("column", "")),
        str(diag.get("missing_name", "")),
        str(diag.get("given_type", "")),
        str(diag.get("expected_type", "")),
        str(diag.get("failing_tactic", "")),
    ])


def _format_diagnosis_block(diag: dict[str, Any], *, turn: int, candidate_digest: str) -> str:
    """Tanıyı adaya bağlı, sınıf alanlarıyla sınırlı bir prompt bloğuna çevirir."""
    lines = [
        f"=== STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN {turn} "
        f"(candidate digest `{candidate_digest}`) ===",
        f"Class: {diag.get('class', 'UNKNOWN')}",
    ]
    loc = diag.get("location") or {}
    if loc.get("line"):
        lines.append(f"Location: line {loc.get('line')}, column {loc.get('column')}")
    if diag.get("message"):
        lines.append(f"Message: {diag['message']}")
    if diag.get("missing_name"):
        lines.append(f"Missing name: `{diag['missing_name']}`")
    if diag.get("given_type") or diag.get("expected_type"):
        lines.append(f"Given type:    {diag.get('given_type') or '(not extracted)'}")
        lines.append(f"Expected type: {diag.get('expected_type') or '(not extracted)'}")
    if diag.get("offending_expr"):
        lines.append(f"Offending expression: `{diag['offending_expr']}`")
    if diag.get("application"):
        lines.append(f"In application: `{diag['application']}`")
    if diag.get("failing_tactic"):
        lines.append(f"Failing tactic: `{diag['failing_tactic']}`")
    if diag.get("open_goal"):
        lines.append("Remaining goal:\n" + str(diag["open_goal"]))
    if diag.get("local_hypotheses"):
        lines.append("Local hypotheses:\n" + "\n".join(f"- {h}" for h in diag["local_hypotheses"]))
    if diag.get("nearby_lines"):
        lines.append("Nearby lines:\n" + str(diag["nearby_lines"]))
    if diag.get("missing_fields"):
        lines.append(
            "Fields that could NOT be extracted (do not guess them): "
            + ", ".join(str(f) for f in diag["missing_fields"])
        )
    if diag.get("non_mathematical_signals"):
        lines.append("Non-mathematical signals present: " + ", ".join(str(s) for s in diag["non_mathematical_signals"]))
    lines.append(f"Required action: {diag.get('action', '')}")
    lines.append(
        "This diagnosis belongs ONLY to the candidate above; do not carry it over to a different draft."
    )
    return "\n".join(lines)


# Bir turda derleme denemesine hiç ulaşılamayan red kodları: bunlar "matematik
# ilerlemesi yok" turlarıdır ve token israfıdır.
_STALL_REJECTION_CODES = frozenset({
    "GATE2_FORBIDDEN_ESCAPE_HATCH",
    "GATE2_FORBIDDEN_NAMESPACE",
    "NO_LEAN_BLOCK",
    "SURRENDER_REJECTED",
    "MODEL_REFUSED",
    "MODEL_EXCEPTION",
    "REDUCTION_NOT_ALLOWED",
    "MISSING_SUBGOALS_JSON",
})

_SURRENDER_RE = re.compile(    r"(?:open\s+(?:millennium\s+|mathematical\s+|higher-rank\s+|bsd\s+|conjecture\s+)?problem|"
    r"open\s+(?:higher-rank|bsd)\b|"
    r"unprovable|"
    r"no\s+sorry-free\s+(?:direct\s+)?proof|"
    r"proof\s+is\s+not\s+available|"
    r"no\s+theorem\s+in\s+scope|"
    r"cannot\s+(?:be\s+(?:proved|constructed)|prove|emit|provide)\s+(?:this|the\s+target|a\s+genuine|without)?|"
    r"impossible\s+to\s+prove|beyond\s+(?:current|known)\s+(?:mathematics|methods)|"
    r"without\s+an?\s+(?:unproved\s+)?(?:axiom|sorry|escape\s+hatch)|"
    r"kanıtlanamaz|ispatlanamaz|çözülemez)",
    flags=re.IGNORECASE,
)


class BSDResearchJournal:
    """Thread-safe persistent journal + live activity feed for the Web UI."""

    def __init__(self, reports_dir: Path, *, latest_filename: str = "latest_activity.json") -> None:
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.reports_dir / "research_journal.jsonl"
        self.latest_path = self.reports_dir / (str(latest_filename or "latest_activity.json"))
        self._lock = threading.RLock()

    def update_live_activity(self, payload: dict[str, Any]) -> None:
        with self._lock:
            data = dict(payload)
            data["updated_at"] = _now_str()
            data["updated_epoch"] = time.time()
            atomic_write_text_safe(
                self.latest_path,
                json.dumps(data, ensure_ascii=False, indent=2),
            )

    def read_live_activity(self) -> dict[str, Any]:
        with self._lock:
            if not self.latest_path.exists():
                return {}
            try:
                raw = json.loads(self.latest_path.read_text(encoding="utf-8-sig"))
                return raw if isinstance(raw, dict) else {}
            except Exception:
                return {}

    def record_attempt(self, entry: dict[str, Any]) -> None:
        with self._lock:
            with self.jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def load_attempts(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if not self.jsonl_path.exists():
                return []
            out: list[dict[str, Any]] = []
            try:
                for line in self.jsonl_path.read_text(encoding="utf-8-sig").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            out.append(obj)
                    except Exception:
                        continue
            except OSError:
                return []
            if limit > 0:
                return out[-limit:]
            return out

    def get_attempt(self, attempt_id: str) -> dict[str, Any] | None:
        for item in reversed(self.load_attempts(limit=500)):
            if item.get("attempt_id") == attempt_id:
                return item
        return None

    def build_recent_notes(self, max_items: int = 6) -> str:
        items = self.load_attempts(limit=max_items)
        if not items:
            return "(No prior research attempts logged yet.)"
        lines: list[str] = []
        for it in items:
            st = "ACCEPTED" if it.get("accepted") else f"REJECTED({it.get('rejection_code')})"
            idea = str(it.get("last_idea") or "").replace("\n", " ")[:180]
            lines.append(
                f"- `{it.get('attempt_id')}` on `{it.get('node_id')}` [{st}] "
                f"(model={it.get('served_model')}, turns={it.get('turns_used')}): {idea}"
            )
        return "\n".join(lines)

    def model_stats(self, attempts: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
        stats: dict[str, dict[str, Any]] = {}
        rows = attempts if attempts is not None else self.load_attempts(limit=500)
        for att in rows:
            for tr in att.get("turn_history") or []:
                m = str(tr.get("served_model") or att.get("served_model") or "unknown")
                rec = stats.setdefault(m, {
                    "calls": 0,
                    "accepted": 0,
                    "compile_errors": 0,
                    "total_tokens": 0,
                    "total_duration_s": 0.0,
                })
                rec["calls"] += 1
                if tr.get("accepted"):
                    rec["accepted"] += 1
                if tr.get("rejection_code") == "LEAN_COMPILE_ERROR":
                    rec["compile_errors"] += 1
                rec["total_tokens"] += int(tr.get("total_tokens") or 0)
                rec["total_duration_s"] = round(rec["total_duration_s"] + float(tr.get("duration_s") or 0.0), 2)
        return stats


def _choose_unique_namespace(wall: Any, attempt_id: str) -> str:
    """Returns a `BSD.Verified.Attempt_*` namespace guaranteed not to collide with existing verified modules."""
    base_ns = f"BSD.Verified.Attempt_{re.sub(r'[^A-Za-z0-9_]', '_', attempt_id)}"
    existing: set[str] = set()
    getter = getattr(wall, "existing_verified_namespaces", None)
    if callable(getter):
        try:
            existing = set(getter())
        except Exception:
            existing = set()
    if base_ns not in existing:
        return base_ns
    suffix = 2
    while f"{base_ns}_{suffix}" in existing:
        suffix += 1
    return f"{base_ns}_{suffix}"


class BSDZeroEscapeExplorer:
    """Multi-turn Zero-Escape BSD autonomous researcher with RH/GRH + live user upload context."""

    def __init__(
        self,
        wall: BSDKernelSubmissionWall,
        dag: BSDProofDAG,
        journal: BSDResearchJournal,
        knowledge: BSDKnowledgeStore | None = None,
        idea_lab: BSDIdeaLab | None = None,
        mathlib_search: BSDMathlibSearch | None = None,
        literature_scout: BSDLiteratureScout | None = None,
        *,
        enable_idea_synthesis: bool = False,
    ) -> None:
        self.wall = wall
        self.dag = dag
        self.journal = journal
        self.knowledge = knowledge or get_bsd_knowledge_store()
        self.idea_lab = idea_lab or BSDIdeaLab(journal.reports_dir / "idea_lab.json")
        wall_lean_dir = getattr(wall, "lean_dir", None)
        self.mathlib_search: BSDMathlibSearch | None = mathlib_search or (
            BSDMathlibSearch(wall_lean_dir, journal.reports_dir / "mathlib_index.sqlite")
            if wall_lean_dir
            else None
        )
        self.literature_scout: BSDLiteratureScout | None = literature_scout
        self.enable_idea_synthesis = bool(enable_idea_synthesis)
        self.last_prompt_diagnostics: dict[str, int] = {}

    def run_node_attempt(
        self,
        model: Any,
        *,
        attempt_id: str,
        node_id: str,
        max_turns: int = 5,
        thinking_mode: str = "auto",
        repair_model: Any = None,
        referee_model: Any = None,
        on_progress: Any = None,
        worker_focus: str = "",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        self.dag.reload()
        node = self.dag.get_node(node_id)
        if node is None:
            raise KeyError(f"Unknown BSD DAG node: {node_id}")

        try:
            verified_modules_now = sorted(str(m) for m in (self.wall.verified_modules() or []))
        except Exception:
            verified_modules_now = None
        repeat_constraints = self.dag.compute_repeat_constraints(
            self.journal.load_attempts(limit=0),
            worker_focus=worker_focus,
            verified_modules=verified_modules_now,
        )
        active_repeat = repeat_constraints.get(node_id)

        allow_reduction = self.dag.allow_reduction_for_node(node_id)
        ancestor_types = self.dag.ancestor_types(node_id)
        ancestor_modules = self.dag.ancestor_reduction_modules(node_id)
        # TOKEN BUDAMA: duvar ozeti ve DAG ozeti odakli/kompakt sekilde alinir.
        # Eski hali her turda ~28k + ~16k karakter tasiyordu (toplam tokenin
        # %60'i). Icerik korunur, hacim duser.
        try:
            ctx_summary = self.wall.build_context_summary(compact=True)
        except TypeError:
            ctx_summary = self.wall.build_context_summary()
        ref_defs_block = self.wall.get_referenced_verified_definitions(
            [node.lean_type, *ancestor_types],
            module_names=ancestor_modules,
        )
        try:
            dag_summary = self.dag.build_dag_status_summary(focus_node_id=node_id)
        except TypeError:
            dag_summary = self.dag.build_dag_status_summary()
        hist_notes = self.journal.build_recent_notes(max_items=6)
        # Fresh reload of built-in RH/GRH proof context + ALL live user-uploaded documents!
        seen_user_doc_ids: set[str] = {
            str(d.get("doc_id") or "")
            for d in self.knowledge.list_documents(include_builtin=False)
            if d.get("enabled", True)
        }
        knowledge_ctx = self.knowledge.build_agent_prompt_context(
            node_title=node.title,
            node_lean_type=node.lean_type,
        )
        lit_ctx = ""
        rh_block = ""
        if self.literature_scout is not None:
            try:
                if on_progress:
                    on_progress(f"{attempt_id} ({node.node_id}) LITERATURE_SCOUT [OpenAlex/Crossref]")
                scout_res = self.literature_scout.scout_for_node(
                    node.node_id,
                    node.title,
                    node.lean_type,
                    max_papers=6,
                )
                newly_added = int(scout_res.get("newly_added", 0) or 0)
                if newly_added > 0:
                    self.dag.journal(
                        f"{attempt_id} {node.node_id}: Literatür Tarayıcısı (+{newly_added} yeni makale, "
                        f"toplam={scout_res.get('total_cached', 0)})"
                    )
                lit_ctx = self.literature_scout.build_prompt_context(
                    node.node_id,
                    node.title,
                    node.lean_type,
                    limit=5,
                )
                if lit_ctx:
                    knowledge_ctx = f"{knowledge_ctx}\n\n{lit_ctx}".strip()
            except Exception as exc:  # noqa: BLE001
                self.dag.journal(f"{attempt_id} {node.node_id}: Literatür taraması atlandı ({exc})")

        if self.mathlib_search is not None:
            try:
                rh_hits = self.mathlib_search.lookup_rh_grh_for_node(
                    node.lean_type,
                    node.title,
                    limit=5,
                )
                rh_block = self.mathlib_search.format_search_results(
                    rh_hits,
                    heading="RH/GRH PROOF CORPUS MATCHES (Alpöge–Claude Lean + Notes — IDEA/TECHNIQUE REFERENCE ONLY, NOT IMPORTABLE IN bsd_v1_lean)",
                )
                if rh_block:
                    knowledge_ctx = f"{knowledge_ctx}\n\n{rh_block}".strip()
            except Exception:
                rh_block = ""
        self.idea_lab.reload()
        if self.enable_idea_synthesis and model is not None and self.idea_lab.needs_synthesis(node):
            if on_progress:
                on_progress(f"{attempt_id} ({node.node_id}) IDEA_SYNTHESIS [R:HYPOTHESIS_SYNTHESIZER]")
            self.journal.update_live_activity({
                "state": "IDEATING",
                "attempt_id": attempt_id,
                "node_id": node.node_id,
                "node_title": node.title,
                "turn": 0,
                "max_turns": max_turns,
                "role": "R:HYPOTHESIS_SYNTHESIZER",
                "target_model": str(getattr(model, "model_id", "") or ""),
                "served_model": str(getattr(model, "model_id", "") or ""),
                "last_idea": "Fikir ve Capraz Sentez Laboratuvari yeni kopru hipotezleri uretiyor...",
            })
            try:
                synth_ideas = self.idea_lab.run_synthesis_session(
                    model=model,
                    skeptic_model=referee_model or repair_model,
                    node=node,
                    knowledge_ctx=knowledge_ctx,
                    rh_corpus_ctx=rh_block,
                    literature_ctx=lit_ctx,
                    verified_summary=ctx_summary,
                    dag_summary=dag_summary,
                    on_progress=on_progress,
                )
                if synth_ideas:
                    n_prom = sum(1 for i in synth_ideas if i.skeptic_verdict == "PROMISING")
                    n_py = sum(1 for i in synth_ideas if i.python_passed is True)
                    self.dag.journal(
                        f"{attempt_id} {node.node_id}: Fikir Sentezi (+{len(synth_ideas)} kopru hipotezi, "
                        f"{n_prom} umut verici, {n_py} Python doğrulamalı)"
                    )
            except Exception as exc:  # noqa: BLE001
                self.dag.journal(f"{attempt_id} {node.node_id}: Fikir Sentezi atlandi ({exc})")

        idea_lab_ctx, active_idea_ids = self.idea_lab.build_prompt_context(node.node_id, limit=3)
        mathlib_hints_block = ""
        mathlib_hits_count = 0
        if self.mathlib_search is not None:
            try:
                # Havuz genis tutulur: dogru lemma (adi hedefin ifadesinden farkli
                # olabilen) bm25 siralamasinda 14. civide olabiliyor. Siralamayi
                # motorun/modelin isi; onemli olan dogru lemma'nin PROMPT'A GIRMESI.
                target_hits = self.mathlib_search.lookup_for_target_type(
                    node.lean_type,
                    node.title,
                    limit=16,
                )
                mathlib_hits_count = len(target_hits)
                mathlib_hints_block = self.mathlib_search.format_search_results(
                    target_hits,
                    heading="RELEVANT LOCAL MATHLIB & VERIFIED BSD DECLARATIONS",
                )
                if mathlib_hints_block:
                    mathlib_hints_block += (
                        "\n\nREUSE RULE: If any declaration above already states the goal "
                        "(or a lemma whose conclusion is the goal), you MUST import and apply it "
                        "instead of re-deriving it. Do not re-discover existing Mathlib results."
                    )
            except Exception as exc:  # noqa: BLE001
                # BOS IPUCU SESSIZLIGI YASAK: bos prompt gondermek, modelin bos doldurmasina
                # ve "bozuk" bir tur uretmesine yol aciyordu. Artik kaydedilir ve
                # belirgince isaretlenir.
                mathlib_hints_block = (
                    "[MATHLIB LOOKUP UNAVAILABLE] Local Mathlib index could not be queried "
                    f"({type(exc).__name__}: {exc}). Do NOT guess Mathlib lemma names; prefer "
                    "self-contained proofs or state the needed lemma as an explicit hypothesis."
                )
                self.dag.journal(
                    f"{attempt_id} {node.node_id}: Mathlib arama basarisiz "
                    f"({type(exc).__name__}) — bos ipucu gonderilmiyor."
                )
        safe_ns = _choose_unique_namespace(self.wall, attempt_id)

        if allow_reduction:
            # DEKOMPOZISYON SPIRALI KIRILDI: Ayni red kodu tekrarlaniyorsa ve
            # taslak hatasi AZALMIYORSA yeni dal dogurmak yerine strateji degistirilir.
            # Eski davranis: her basarisiz denemeden sonra otomatik dekompozisyona
            # yonelme -> DAG sonsuz büyür, gerçek matematik hiç ilerlemez.
            same_code_streak = 0
            if node.last_rejection:
                same_code_streak = 1
            no_progress = node.stale_failures >= 2 or (
                node.attempts >= 3 and not node.best_partial_draft
            )
            if same_code_streak and no_progress and node.attempts >= 3:
                mode_rule = (
                    "NO-DECOMPOSITION RULE (progress stall detected): Previous attempts on this node "
                    "repeated the same failure mode without reducing the Lean error count. "
                    "DO NOT produce a `[MODE]: VERIFIED_REDUCTION` — that creates a new subtree instead of "
                    "progress. You MUST use `[MODE]: DIRECT_CLOSE` and attack the exact "
                    "`[LOCKED_LEAN_TYPE]`. First re-read the RELEVANT LOCAL MATHLIB declarations above and "
                    "APPLY an existing lemma instead of re-deriving it. If the goal genuinely needs new "
                    "mathematics, produce the strongest partial DIRECT_CLOSE draft you can."
                )
            elif node.attempts >= 1 and not node.best_partial_draft:
                mode_rule = (
                    "STRATEGIC DECOMPOSITION ENCOURAGED: Previous direct attempt(s) did not close this node. "
                    "You may EITHER prove `[LOCKED_LEAN_TYPE]` directly (`[MODE]: DIRECT_CLOSE`) OR produce a "
                    "mathematically substantive `[MODE]: VERIFIED_REDUCTION` (2–4 genuinely simpler, non-vacuous, "
                    "non-tautological Lean 4 subgoals + 0-sorry reduction proof `Sub_1 → ... → Sub_k → <LOCKED_LEAN_TYPE>`). "
                    "NEVER spin on trivial subgoals and NEVER surrender!"
                )
            else:
                mode_rule = (
                    "Choose EITHER `[MODE]: DIRECT_CLOSE` (prove exact `[LOCKED_LEAN_TYPE]`) OR "
                    "`[MODE]: VERIFIED_REDUCTION` (declare 2–4 mathematically meaningful, non-vacuous, non-tautological "
                    "`[SUBGOALS]` and prove `Sub_1 → ... → Sub_k → <LOCKED_LEAN_TYPE>` with ZERO `sorry`)."
                )
        else:
            mode_rule = (
                "REDUCTION DISABLED AT THIS DEPTH/LEAF CAP: you MUST use `[MODE]: DIRECT_CLOSE` "
                "and prove exact `[LOCKED_LEAN_TYPE]` directly."
            )

        draft_block = ""
        if node.best_partial_draft:
            dp = node.best_partial_draft
            mode_rule = (
                "PARTIAL-DRAFT CLOSURE PRIORITY: A near-complete Lean draft exists below — prioritize "
                "fixing its compiler/type errors with `[MODE]: DIRECT_CLOSE` before splitting! "
                + mode_rule
            )
            draft_block = (
                "\n=== PREVIOUS BEST PARTIAL DRAFT ON THIS NODE ===\n"
                f"Prior Attempt: `{dp.get('attempt_id')}` | Remaining Errors: `{dp.get('error_count')}`\n"
                f"```lean\n{dp.get('lean_code', '')}\n```\n"
                f"Diagnostics:\n{dp.get('diagnostics', '')}\n"
            )

        current_hint = (node.human_hint or "").strip()
        hint_updated_live = False

        sys_prompt = (
            "You are a Frontier Research Mathematician inside the REINMANN BSD Autonomous Discovery Engine, "
            "attacking the Birch and Swinnerton-Dyer (BSD) Conjecture in Lean 4.33.1 + Mathlib.\n\n"
            "CORE SCIENTIFIC MISSION & ANTI-LAZINESS RULES:\n"
            "1. **REAL MATHEMATICAL WORK ONLY**: You MUST actively work on the locked BSD node using deep arithmetic geometry, "
            "analytic number theory, modular forms, Iwasawa theory, Euler systems (Kolyvagin / Gross–Zagier / Beilinson–Flach), "
            "height pairings, 2-descent / Selmer groups, AND the locally available Alpöge–Claude RH/GRH proof techniques "
            "(iterated theta lifts, Kudla seesaw, Siegel–Weil exchange, Rallis inner product, finite-level Selmer bounds, product-formula height cancellation).\n"
            "2. **STRICT ANTI-SURRENDER MANDATE**: NEVER say a node is 'an open problem', 'unprovable', 'impossible', or "
            "'requires axioms/sorry'. Surrendering or writing commentary without Lean 4 code is an immediate failure. "
            "If a node is too large for a single proof, DO NOT give up — decompose it via `[MODE]: VERIFIED_REDUCTION` into "
            "2–4 genuinely simpler, mathematically meaningful, kernel-verified subgoals!\n"
            "3. **ZERO-ESCAPE & ZERO-CHEATING WALL**:\n"
            "   - Unanchored side lemmas are REJECTED at Gate 4.\n"
            "   - `sorry`, `admit`, `axiom`, `native_decide`, `opaque`, `sorryAx`, `...` placeholders, and `import Challenge` are AUTO-REJECTED.\n"
            "   - NEVER call `formal-conjectures` sorry stubs (`EllipticCurveRank.mordell_weil`, `HasseWeil.exists_hasAnalyticContinuation_rat`) — Gate 5 catches `sorryAx` transitively!\n"
            "   - Trivial/tautological subgoals (provable by `simp`/`rfl`/`omega`/`decide`), vacuous/false subgoals (`False`), and parent restatements are AUTO-REJECTED at Gate 4.5.\n"
            "   - **NO TEXTBOOK ALGEBRA LEAVES / NO FALSE QUANTIFIER SWAPS**: NEVER spawn generic abstract-algebra subgoals like `∀ (M : Type) [AddCommGroup M], ...` (prove helper algebra inline as `private lemma`s!). NEVER split `∃ x, P x ∧ Q x` into `(∃ x, P x)` + `(∀ x, P x → Q x)` (false universalization — zero-padded maps violate it!).\n"
            "   - **MATHLIB MEROMORPHIC SOUNDNESS RULE**: `HasseWeil.HasMeromorphicContinuation E L` ONLY states `Meromorphic L` (`MeromorphicAt L x` away from isolated points) + `3/2 < s.re → L s = E.LSeries s`. It NEVER implies `AnalyticAt ℂ L 1`, `ContinuousAt L 1`, or `L 1 ≠ 0` (counterexample: `Function.update L 1 999` preserves `HasMeromorphicContinuation` and `meromorphicOrderAt L 1`, yet fails `AnalyticAt ℂ L 1`!). If any subgoal needs `AnalyticAt` or derivatives (`iteratedDeriv`) at `s = 1`, you MUST either work directly with `meromorphicOrderAt`/`meromorphicTrailingCoeffAt`, assume `HasAnalyticContinuation E L`, or existentially introduce a normalized representative `∃ L' : ℂ → ℂ, L' =ᶠ[𝓝[≠] 1] L ∧ AnalyticAt ℂ L' 1`.\n"
            "   - Repackaging equivalent algebraic conclusions (e.g., bouncing between `finrank=0`, `rank=0`, `Finite E.Point`, and pointwise torsion) is REJECTED as `REDUCTION_EQUIVALENCE_PING_PONG`; introduce genuine deeper arithmetic/analytic structure (Selmer bounds, Heegner points, modular parametrizations, Kolyvagin classes, height pairings).\n"
            "   - Start your Lean file with `import Statement`, `import BSD`, and a brief `/-! ... -/` module docstring.\n"
            f"   - Put ALL declarations inside your isolated namespace `{safe_ns}`. NEVER open `Statement`, `Challenge`, `BSD.Core`, `BSD.Candidates`, or `BSD.Verified`.\n"
            "4. **USE LIVE USER DOCUMENTS**: Carefully check `USER-UPLOADED RESEARCH DOCUMENTS` below. Whenever a user document "
            "is relevant, explicitly explain how you apply it in `[USER_DOCS_USED]`.\n"
            "4b. **CROSS-BRIDGE IDEA LAB**: Whenever `IDEA & CROSS-BRIDGE SYNTHESIS LAB` appears below, build your proof or subgoal split "
            "around the highest-priority `IDEA_xxxx` cross-bridge hypothesis (citing its `IDEA_xxxx` ID in `[IDEA]`), "
            "and NEVER repeat any approach listed under `REFUTED IDEA PITFALLS`.\n"
            "4c. **LOCAL MATHLIB 4.33.1 & RH/GRH CORPUS SEARCH**: Use exact lemma/API names from `RELEVANT LOCAL MATHLIB & VERIFIED BSD DECLARATIONS` "
            "or `AUTO-LOOKUP MATHLIB MATCHES`. If you need a Mathlib 4.33.1 lemma name, optionally include `[MATHLIB_SEARCH]: <2-5 keywords>`. "
            "To inspect how the local Alpöge–Claude RH/GRH Lean proofs or notes handle a technique (for idea transfer only — NOT importable), "
            "optionally include `[RH_SEARCH]: <2-5 keywords>`.\n"
            "5. **CODE-FIRST TOKEN DISCIPLINE**: Keep prose sections concise (2–4 sentences each) so you ALWAYS emit the full, "
            "compilable ```lean ... ``` block within token limits.\n"
            f"6. You have up to {max_turns} Lean 4.33.1 compiler feedback turns to refine and close your submission.\n\n"
            "REQUIRED OUTPUT FORMAT:\n"
            "[IDEA]: <concise mathematical strategy for this node (2-4 sentences)>\n"
            "[RH_GRH_BRIDGE]: <how Alpöge–Claude RH/GRH results or techniques inform this step, or N/A>\n"
            "[USER_DOCS_USED]: <list of user-uploaded doc IDs/filenames used and how, or NONE>\n"
            "[MATHLIB_SEARCH]: <optional keyword query for local Mathlib 4.33.1 declaration lookup, or NONE>\n"
            "[RH_SEARCH]: <optional keyword query to search local Alpöge–Claude RH/GRH Lean proofs & notes, or NONE>\n"
            "[MODE]: DIRECT_CLOSE | VERIFIED_REDUCTION\n"
            "[SUBGOALS]: (REQUIRED when MODE=VERIFIED_REDUCTION — 2 to 4 standalone Lean 4 Prop types)\n"
            "```json\n"
            "[{\"id\": \"Step1\", \"title\": \"Short descriptive title\", \"lean_type\": \"∀ ..., ...\"}, "
            "{\"id\": \"Step2\", \"title\": \"Short descriptive title\", \"lean_type\": \"∀ ..., ...\"}]\n"
            "```\n"
            "[PYTHON_SCRATCHPAD]: (optional bounded SymPy/mpmath elliptic-curve or algebraic test)\n"
            "```python\n...\n```\n"
            "[LEAN4_PROOF]: (REQUIRED — complete compilable Lean 4.33.1 module)\n"
            f"```lean\nimport Statement\nimport BSD\n\nnamespace {safe_ns}\n\n"
            "-- For DIRECT_CLOSE: theorem proving exact [LOCKED_LEAN_TYPE]\n"
            "-- For VERIFIED_REDUCTION: theorem proving (Sub1) → (Sub2) → ... → ([LOCKED_LEAN_TYPE])\n"
            f"\nend {safe_ns}\n```"
        )

        ref_defs_section = f"\n{ref_defs_block}\n" if ref_defs_block else ""
        mathlib_hints_section = f"\n{mathlib_hints_block}\n" if mathlib_hints_block else ""
        idea_section = f"{idea_lab_ctx}\n\n" if idea_lab_ctx else ""
        # TOKEN HARCAMASI DENETIMI: promptun hangi bloklardan olustugunu olc.
        # Prompt tokenlari toplam harcamada %80+ olabiliyor; hangi blogun
        # sise yedigini bilmeden "kucult" stratejisi uretilemez.
        prompt_block_sizes = {
            "dag_summary": len(dag_summary),
            "knowledge_ctx": len(knowledge_ctx),
            "idea_lab_ctx": len(idea_lab_ctx),
            "verified_ctx_summary": len(ctx_summary),
            "ref_defs": len(ref_defs_block),
            "mathlib_hints": len(mathlib_hints_block),
            "journal_notes": len(hist_notes),
            "system_prompt": len(sys_prompt),
            "total_base": 0,
        }
        self.last_prompt_diagnostics = prompt_block_sizes
        repeat_block = ""
        if active_repeat:
            repeat_block = (
                "\n=== REPEAT LIMIT ACTIVE ON THIS TARGET (same normalized proof body, same essential "
                "error, no error-count decrease across 3 consecutive full attempts) ===\n"
                f"Previous attempts: {', '.join(active_repeat.get('attempt_ids') or [])}\n"
                f"Submission mode already used: `{active_repeat.get('mode')}`\n"
                f"Proof approach already tried ({active_repeat.get('method_basis')}): "
                f"`{active_repeat.get('method')}`\n"
                f"Normalized first essential Lean error: {active_repeat.get('essential_error')}\n"
                f"Error count: first={active_repeat.get('error_count_first')} "
                f"last={active_repeat.get('error_count_last')}\n"
                "You MUST change the method/strategy: re-sending the same draft or the same proof "
                "route is not acceptable. Explicitly state in `[IDEA]` how the new approach differs "
                "from the one above and why it addresses that exact error.\n"
            )
        base_prompt = (
            f"[ATTEMPT_ID]: {attempt_id}\n"
            f"[NODE_ID]: {node.node_id}\n"
            f"[NODE_TITLE]: {node.title}\n"
            f"[LOCKED_LEAN_TYPE]: {node.lean_type}\n"
            f"[MODE_POLICY]: {mode_rule}\n\n"
            f"=== PROOF DAG STATUS ===\n{dag_summary}\n\n"
            f"{knowledge_ctx}\n\n"
            f"{idea_section}"
            f"{ctx_summary}\n"
            f"{ref_defs_section}"
            f"{mathlib_hints_section}"
            f"{draft_block}\n"
            f"{repeat_block}"
            f"=== RECENT RESEARCH JOURNAL ===\n{hist_notes}\n\n"
            f"Work rigorously on locked BSD node `{node.node_id}` now:"
        )
        conversation_prompt = base_prompt
        prior_turn_notes: list[str] = []
        latest_feedback_block = ""
        live_injected_docs_block = ""
        force_repair_next = False
        last_diagnosis_key = ""
        last_diagnosis_turn = 0

        p_toks = 0
        c_toks = 0
        served_model = str(getattr(model, "model_id", "") or "")
        last_res: WallSubmissionResult | None = None
        last_gate_mode = ""
        last_lean_code = ""
        last_submitted_lean_code = ""
        last_idea = ""
        last_rh_bridge = ""
        last_user_docs = ""
        last_raw_excerpt = ""
        best_attempt_code = ""
        best_attempt_diag = ""
        best_attempt_stage = ""
        best_attempt_err_cnt = 10**6
        turn_history: list[dict[str, Any]] = []
        propagation_results: list[WallSubmissionResult] = []
        created_children: list[dict[str, Any]] = []
        cited_docs_all: list[str] = []
        force_no_think_next = False
        instant_recoveries = 0
        consecutive_repair_turns = 0
        empty_turn_streak = 0
        stalled_no_lean = False
        stall_streak = 0

        for turn in range(1, max(1, int(max_turns)) + 1):
            turn_t0 = time.perf_counter()

            # Check for any brand-new user documents or updated human_hint added mid-attempt!
            if turn > 1:
                self.dag.reload()
                fresh_node = self.dag.get_node(node_id)
                if fresh_node is not None:
                    fresh_hint = (fresh_node.human_hint or "").strip()
                    if fresh_hint != current_hint:
                        current_hint = fresh_hint
                        hint_updated_live = bool(fresh_hint)

                new_doc_blocks: list[str] = []
                for udoc in self.knowledge.list_documents(include_builtin=False):
                    did = str(udoc.get("doc_id") or "")
                    if not udoc.get("enabled", True) or not did or did in seen_user_doc_ids:
                        continue
                    seen_user_doc_ids.add(did)
                    _meta, dtxt = self.knowledge.get_document(did)
                    if dtxt.strip():
                        new_doc_blocks.append(
                            f"--- [NEW LIVE USER DOC `{did}` | file=`{udoc.get('filename')}`] {udoc.get('title')} ---\n"
                            f"{dtxt.strip()[:3000]}"
                        )
                if new_doc_blocks:
                    live_injected_docs_block += (
                        "\n\n=== NEWLY UPLOADED USER DOCUMENTS (ARRIVED LIVE DURING THIS ATTEMPT!) ===\n"
                        + "\n\n".join(new_doc_blocks)
                    )

            # Compose bounded turn prompt (prevents unbounded context growth across turns)
            parts_p = [base_prompt]
            if current_hint:
                hint_hdr = (
                    "=== HUMAN RESEARCHER HINT FOR THIS NODE (UPDATED LIVE DURING THIS ATTEMPT!) ==="
                    if hint_updated_live
                    else "=== HUMAN RESEARCHER HINT FOR THIS NODE ==="
                )
                parts_p.append(f"{hint_hdr}\n{current_hint}")
            if live_injected_docs_block:
                parts_p.append(live_injected_docs_block)
            if prior_turn_notes:
                parts_p.append("=== EARLIER TURNS SUMMARY ===\n" + "\n".join(prior_turn_notes[-4:]))
            if latest_feedback_block:
                parts_p.append(latest_feedback_block)
            conversation_prompt = "\n\n".join(parts_p)
            prompt_block_sizes["total_base"] = len(conversation_prompt)

            active_model = model
            role_used = "R:MATHEMATICIAN"
            can_use_repair = (
                turn > 1
                and repair_model is not None
                and (
                    force_repair_next
                    or (
                        consecutive_repair_turns < 2
                        and last_res is not None
                        and last_res.stage_reached in ("GATE_3_LAKE_BUILD", "GATE_4_KERNEL_LOCK")
                    )
                )
            )
            if can_use_repair:
                active_model = repair_model
                role_used = "R:PROOF_ENGINEER"
                consecutive_repair_turns += 1
            else:
                consecutive_repair_turns = 0
            force_repair_next = False

            active_id = str(getattr(active_model, "model_id", "") or "")
            if on_progress:
                on_progress(f"{attempt_id} ({node.node_id}) Turn {turn}/{max_turns} [{role_used}]")

            self.journal.update_live_activity({
                "state": "THINKING",
                "attempt_id": attempt_id,
                "node_id": node.node_id,
                "node_title": node.title,
                "turn": turn,
                "max_turns": max_turns,
                "role": role_used,
                "target_model": active_id,
                "served_model": served_model,
                "last_idea": last_idea,
                "last_rh_bridge": last_rh_bridge,
                "last_user_docs": last_user_docs,
                "last_lean_code": last_lean_code[:4000],
                "last_stage": last_res.stage_reached if last_res else "STARTING",
                "last_rejection_code": last_res.rejection_code if last_res else "",
                "last_diagnostic": (last_res.rejection_detail if last_res else "")[:1200],
            })

            is_kimi = ("kimi" in active_id.lower()) or str(getattr(active_model, "family", "") or "").lower().startswith("kimi")
            is_ergo = ("ergo" in active_id.lower()) or str(getattr(active_model, "family", "") or "").lower().startswith("ergo")
            mode_t = (thinking_mode or "auto").strip().lower()
            if force_no_think_next:
                use_think: bool | None = False
            elif is_ergo:
                use_think = None if (mode_t == "on" or (mode_t == "auto" and role_used == "R:MATHEMATICIAN")) else False
            else:
                use_think = None if (mode_t == "on" or (mode_t == "auto" and is_kimi)) else False

            # CIKTI BUTCESI: saglayicinin GERCEK tavanindan az istemek ciktiyi
            # yarida kesiyordu (kesilen Lean modulunun kapanis fence'i gelmiyor,
            # motor blogu atiyor -> "NO_LEAN_BLOCK"). Artik tavani soruyoruz;
            # saglayici kendi tavaninda zaten kisar.
            want_tokens = 65536 if is_ergo else (16384 if use_think is None else 8192)
            cap = 0
            for attr in ("max_num_predict", "MAX_NUM_PREDICT"):
                cap = int(getattr(active_model, attr, 0) or 0)
                if cap:
                    break
            if cap:
                want_tokens = max(want_tokens, cap)
            want_tokens = min(want_tokens, 65536)

            req = Request(
                system=sys_prompt,
                prompt=conversation_prompt,
                num_predict=want_tokens,
                temperature=0.6 if is_kimi else 0.3,
                top_p=0.95 if is_kimi else 1.0,
                enable_thinking=use_think,
            )

            try:
                ex, usage = active_model.generate(req)
            except Exception as exc:  # noqa: BLE001
                turn_dt = round(time.perf_counter() - turn_t0, 2)
                turn_history.append({
                    "turn": turn,
                    "role": role_used,
                    "served_model": active_id,
                    "stage": "MODEL_ERROR",
                    "accepted": False,
                    "rejection_code": "MODEL_EXCEPTION",
                    "rejection_detail": str(exc)[:600],
                    "duration_s": turn_dt,
                    "timestamp": _now_str(),
                })
                self.dag.journal(f"{attempt_id} {node.node_id} T{turn}: model istisnasi — {exc}")
                if repair_model is not None and active_model is not repair_model:
                    force_repair_next = True
                    continue
                break

            p_toks += usage.prompt_tokens
            c_toks += usage.completion_tokens
            turn_served = usage.served_model or getattr(active_model, "model_id", "") or active_id
            served_model = turn_served

            raw_resp = _extract_full_body(ex)
            if not raw_resp and ex.error:
                turn_dt = round(time.perf_counter() - turn_t0, 2)
                turn_history.append({
                    "turn": turn,
                    "role": role_used,
                    "served_model": turn_served,
                    "stage": "MODEL_REFUSED",
                    "accepted": False,
                    "rejection_code": "MODEL_REFUSED",
                    "rejection_detail": str(ex.error)[:600],
                    "duration_s": turn_dt,
                    "timestamp": _now_str(),
                })
                self.dag.journal(f"{attempt_id} {node.node_id} T{turn}: model reddi ({turn_served}) — {ex.error}")
                if repair_model is not None and active_model is not repair_model:
                    force_repair_next = True
                continue

            last_raw_excerpt = raw_resp[:3000]
            idea = _extract_field(raw_resp, "IDEA")
            rh_bridge = _extract_field(raw_resp, "RH_GRH_BRIDGE")
            user_docs_used = _extract_field(raw_resp, "USER_DOCS_USED")
            if idea:
                last_idea = idea
            if rh_bridge:
                last_rh_bridge = rh_bridge
            if user_docs_used:
                last_user_docs = user_docs_used

            cited = self.knowledge.record_references(raw_resp)
            for c in cited:
                if c not in cited_docs_all:
                    cited_docs_all.append(c)

            mode_choice = _extract_mode(raw_resp)
            subgoals = _extract_subgoals(raw_resp) if mode_choice == "VERIFIED_REDUCTION" else []
            py_code = _extract_tagged_block(raw_resp, "python")
            py_notes = run_python_scratchpad(py_code) if py_code else ""
            lean_code = _extract_lean_block(raw_resp)
            surrendered = bool(_SURRENDER_RE.search(raw_resp))
            has_real_lean = bool(
                lean_code and re.search(r"\b(?:theorem|lemma)\b", _strip_comments_and_strings(lean_code))
            )
            used_recovery = False

            # Anti-surrender & missing/comment-only Lean-block instant recovery
            if (not has_real_lean or (surrendered and "sorry" in lean_code)) and instant_recoveries < 1:
                instant_recoveries += 1
                surrender_msg = (
                    "ANTI-SURRENDER VIOLATION: Claiming this node is an 'open problem', 'unprovable', or 'not available' "
                    "and emitting comment-only Lean blocks is STRICTLY FORBIDDEN! Do NOT surrender. "
                    + (
                        "Decompose this target with `[MODE]: VERIFIED_REDUCTION` into 2–4 genuinely simpler, "
                        "non-vacuous Lean 4 subgoals and prove the 0-sorry reduction theorem!\n"
                        if allow_reduction
                        else "Prove the exact locked type directly with `[MODE]: DIRECT_CLOSE` and ZERO `sorry`!\n"
                    )
                    if (surrendered or (lean_code and not has_real_lean))
                    else "Your previous reply omitted a valid ```lean``` block with a `theorem` or `lemma`.\n"
                )
                rec_prompt = (
                    f"{conversation_prompt}\n\n"
                    f"=== INSTANT CODE-ONLY RECOVERY (Turn {turn}) ===\n"
                    f"{surrender_msg}"
                    f"Emit concise `[IDEA]`, `[MODE]`, `[SUBGOALS]` (if VERIFIED_REDUCTION), and a FULL compilable "
                    f"```lean ... ``` block inside `namespace {safe_ns}` with ZERO `sorry` and ZERO `axiom`:"
                )
                rec_model = repair_model or active_model
                rec_id = str(getattr(rec_model, "model_id", "") or "").lower()
                rec_fam = str(getattr(rec_model, "family", "") or "").lower()
                rec_is_ergo = ("ergo" in rec_id) or rec_fam.startswith("ergo")
                if on_progress:
                    on_progress(f"{attempt_id} ({node.node_id}) Turn {turn}/{max_turns} RECOVERY")
                try:
                    rec_cap = 0
                    for attr in ("max_num_predict", "MAX_NUM_PREDICT"):
                        rec_cap = int(getattr(rec_model, attr, 0) or 0)
                        if rec_cap:
                            break
                    rec_tokens = 65536 if rec_is_ergo else 8192
                    if rec_cap:
                        rec_tokens = max(rec_tokens, rec_cap)
                    rec_ex, rec_u = rec_model.generate(Request(
                        system=sys_prompt,
                        prompt=rec_prompt,
                        num_predict=min(rec_tokens, 65536),
                        temperature=0.25,
                        top_p=0.95,
                        enable_thinking=False,
                    ))
                    p_toks += rec_u.prompt_tokens
                    c_toks += rec_u.completion_tokens
                    if rec_u.served_model:
                        turn_served = rec_u.served_model
                        served_model = turn_served
                    rec_raw = _extract_full_body(rec_ex)
                    rec_lean = _extract_lean_block(rec_raw)
                    for c in self.knowledge.record_references(rec_raw):
                        if c not in cited_docs_all:
                            cited_docs_all.append(c)
                    if rec_lean and re.search(r"\b(?:theorem|lemma)\b", _strip_comments_and_strings(rec_lean)):
                        used_recovery = True
                        lean_code = rec_lean
                        has_real_lean = True
                        mode_choice = _extract_mode(rec_raw)
                        subgoals = _extract_subgoals(rec_raw) if mode_choice == "VERIFIED_REDUCTION" else []
                        rec_idea = _extract_field(rec_raw, "IDEA")
                        if rec_idea:
                            idea = rec_idea
                            last_idea = rec_idea
                        rec_rh = _extract_field(rec_raw, "RH_GRH_BRIDGE")
                        if rec_rh:
                            rh_bridge = rec_rh
                            last_rh_bridge = rec_rh
                        rec_udocs = _extract_field(rec_raw, "USER_DOCS_USED")
                        if rec_udocs:
                            user_docs_used = rec_udocs
                            last_user_docs = rec_udocs
                        last_raw_excerpt = rec_raw[:3000]
                except Exception:
                    pass

            if mode_choice == "VERIFIED_REDUCTION" and not allow_reduction:
                turn_dt = round(time.perf_counter() - turn_t0, 2)
                feedback = (
                    f"VERIFIED_REDUCTION is disabled for `{node.node_id}` (depth/leaf cap reached). "
                    f"Emit `[MODE]: DIRECT_CLOSE` and prove `{node.lean_type}` directly."
                )
                turn_history.append({
                    "turn": turn,
                    "role": role_used,
                    "served_model": turn_served,
                    "mode": mode_choice,
                    "idea": idea,
                    "rh_grh_bridge": rh_bridge,
                    "user_docs_used": user_docs_used,
                    "stage": "MODE_POLICY_CHECK",
                    "accepted": False,
                    "rejection_code": "REDUCTION_NOT_ALLOWED",
                    "rejection_detail": feedback,
                    "duration_s": turn_dt,
                    "total_tokens": usage.prompt_tokens + usage.completion_tokens,
                    "timestamp": _now_str(),
                })
                prior_turn_notes.append(f"- Turn {turn}: REDUCTION_NOT_ALLOWED (must use DIRECT_CLOSE)")
                latest_feedback_block = f"=== FEEDBACK (Turn {turn}) ===\n{feedback}\n"
                continue

            if not has_real_lean:
                turn_dt = round(time.perf_counter() - turn_t0, 2)
                force_no_think_next = True
                is_comment_evasion = bool(lean_code) and not has_real_lean
                feedback = (
                    (
                        "Your ```lean``` block contained only comments and NO `theorem`/`lemma` declaration! "
                        if is_comment_evasion
                        else "No ```lean ... ``` block found (`NO_LEAN_BLOCK`). "
                    )
                    + (
                        (
                            "Surrendering is FORBIDDEN — use `[MODE]: VERIFIED_REDUCTION` with 2–4 genuine subgoals! "
                            if allow_reduction
                            else "Surrendering is FORBIDDEN — prove the target directly with `[MODE]: DIRECT_CLOSE`! "
                        )
                        if (surrendered or is_comment_evasion)
                        else ""
                    )
                    + f"Output ZERO excess prose and emit the FULL compilable Lean 4 module inside `namespace {safe_ns}` now."
                )
                if py_notes:
                    feedback = f"{py_notes}\n\n{feedback}"
                turn_history.append({
                    "turn": turn,
                    "role": role_used,
                    "served_model": turn_served,
                    "mode": mode_choice,
                    "idea": idea,
                    "rh_grh_bridge": rh_bridge,
                    "user_docs_used": user_docs_used,
                    "python_output": py_notes[:600],
                    "stage": "NO_LEAN_SUBMISSION",
                    "accepted": False,
                    "rejection_code": "SURRENDER_REJECTED" if surrendered else "NO_LEAN_BLOCK",
                    "rejection_detail": feedback,
                    "raw_excerpt": raw_resp[:1200],
                    "duration_s": turn_dt,
                    "total_tokens": usage.prompt_tokens + usage.completion_tokens,
                    "timestamp": _now_str(),
                })
                self.journal.update_live_activity({
                    "state": "FEEDBACK",
                    "attempt_id": attempt_id,
                    "node_id": node.node_id,
                    "node_title": node.title,
                    "turn": turn,
                    "max_turns": max_turns,
                    "role": role_used,
                    "served_model": turn_served,
                    "last_idea": last_idea,
                    "last_rh_bridge": last_rh_bridge,
                    "last_user_docs": last_user_docs,
                    "last_stage": "NO_LEAN_SUBMISSION",
                    "last_rejection_code": "SURRENDER_REJECTED" if surrendered else "NO_LEAN_BLOCK",
                    "last_diagnostic": feedback[:1200],
                    "last_raw_excerpt": last_raw_excerpt[:1600],
                })
                prior_turn_notes.append(f"- Turn {turn}: {'SURRENDER_REJECTED' if surrendered else 'NO_LEAN_BLOCK'}")
                latest_feedback_block = f"=== FEEDBACK (Turn {turn}) ===\n{feedback}\n"
                # TOKEN KORUMA: model arka arkaya Lean kodu URETEMIYORSA denemeyi
                # erken bitir. Deney 1'de 3 denemenin 2'si boyle "bos tur" ile
                # tuketildi (tur basina ~20k prompt token). Bos turda harcanan
                # token, matematik ilerlemesi degil; kirilma noktasi yeterli.
                empty_turn_streak += 1
                if empty_turn_streak >= 2:
                    self.dag.journal(
                        f"{attempt_id} {node.node_id}: TUR KIRILMA (2 ardisik bos Lean turu) — "
                        f"deneme erken bitirildi, token tasarrufu."
                    )
                    stalled_no_lean = True
                    break
                continue

            empty_turn_streak = 0
            force_no_think_next = False
            last_lean_code = lean_code

            if on_progress:
                on_progress(f"{attempt_id} ({node.node_id}) Turn {turn}/{max_turns} VERIFYING_IN_LEAN ({mode_choice})")

            self.journal.update_live_activity({
                "state": "VERIFYING_IN_LEAN",
                "attempt_id": attempt_id,
                "node_id": node.node_id,
                "node_title": node.title,
                "turn": turn,
                "max_turns": max_turns,
                "role": role_used,
                "served_model": turn_served,
                "mode": mode_choice,
                "subgoals": subgoals,
                "last_idea": last_idea,
                "last_rh_bridge": last_rh_bridge,
                "last_user_docs": last_user_docs,
                "last_lean_code": lean_code[:4000],
                "python_output": py_notes[:600],
            })

            audit_transcript: dict[str, Any] = {}
            if mode_choice == "VERIFIED_REDUCTION":
                if not subgoals:
                    wall_res = WallSubmissionResult(
                        accepted=False,
                        stage_reached="GATE_1_REDUCTION_SPEC",
                        rejection_code="MISSING_SUBGOALS_JSON",
                        rejection_detail="MODE=VERIFIED_REDUCTION requires a valid `[SUBGOALS]: [...]` JSON array of 2–4 subgoals.",
                        claimed_target=f"REDUCTION:{node.node_id}",
                    )
                else:
                    skeptic_ok, skeptic_code, skeptic_crit = (True, "OK", "")
                    eff_referee = referee_model or repair_model or model
                    if self.enable_idea_synthesis:
                        if on_progress:
                            on_progress(f"{attempt_id} ({node.node_id}) Turn {turn}/{max_turns} SUBGOAL_SKEPTIC_AUDIT")
                        skeptic_ok, skeptic_code, skeptic_crit, audit_transcript = self.idea_lab.audit_reduction_subgoals(
                            skeptic_model=eff_referee,
                            proposer_model=active_model,
                            node=node,
                            subgoals=subgoals,
                            on_progress=on_progress,
                        )
                        init_v = audit_transcript.get("initial_verdict", "")
                        if init_v in ("CHALLENGE", "REJECT") or not skeptic_ok:
                            self.dag.journal(
                                f"CAPRAZ_SORGU {attempt_id} ({node.node_id}): hakem={audit_transcript.get('referee_model', '?')} "
                                f"-> {init_v} -> karar={audit_transcript.get('final_verdict', '?')} ({skeptic_code}): {skeptic_crit[:160]}"
                            )
                    if not skeptic_ok:
                        qa_note = ""
                        if audit_transcript.get("questions"):
                            qa_note += "\nReferee Questions: " + " | ".join(audit_transcript["questions"][:3])
                        if audit_transcript.get("proposer_defense"):
                            qa_note += "\nYour Defense: " + str(audit_transcript["proposer_defense"])[:400]
                        wall_res = WallSubmissionResult(
                            accepted=False,
                            stage_reached="GATE_4_5_SKEPTIC_SUBGOAL_AUDIT",
                            rejection_code=f"SKEPTIC_{skeptic_code}",
                            rejection_detail=(
                                f"Cross-model referee ({audit_transcript.get('referee_model', 'R:SKEPTIC')}) "
                                f"rejected proposed split ({skeptic_code}): {skeptic_crit}{qa_note}"
                            ),
                            claimed_target=f"REDUCTION:{node.node_id}",
                        )
                    else:
                        last_submitted_lean_code = lean_code
                        wall_res = self.wall.submit_dag_verified_reduction(
                            lean_code,
                            node_id=node.node_id,
                            node_type_expr=node.lean_type,
                            subgoals=subgoals,
                            ancestor_types=ancestor_types,
                            stem_hint=f"{attempt_id}_T{turn}",
                        )
            else:
                last_submitted_lean_code = lean_code
                wall_res = self.wall.submit_dag_direct_close(
                    lean_code,
                    node_id=node.node_id,
                    node_type_expr=node.lean_type,
                    challenge_target=node.challenge_target,
                    millennium_halt=node.millennium_halt,
                    stem_hint=f"{attempt_id}_T{turn}",
                )

            last_res = wall_res
            last_gate_mode = mode_choice
            if on_progress:
                verdict = "ACCEPTED" if wall_res.accepted else f"REJECTED:{wall_res.rejection_code or wall_res.stage_reached}"
                on_progress(f"{attempt_id} ({node.node_id}) Turn {turn}/{max_turns} VERIFIED ({verdict})")
            turn_dt = round(time.perf_counter() - turn_t0, 2)
            turn_rec = {
                "turn": turn,
                "role": role_used,
                "served_model": turn_served,
                "mode": mode_choice,
                "subgoals": subgoals,
                "subgoal_audit": audit_transcript or None,
                "idea": idea,
                "rh_grh_bridge": rh_bridge,
                "user_docs_used": user_docs_used,
                "python_code": py_code[:1200] if py_code else "",
                "python_output": py_notes[:800],
                "lean_code": lean_code[:6000],
                "stage": wall_res.stage_reached,
                "accepted": wall_res.accepted,
                "rejection_code": wall_res.rejection_code or ("ACCEPTED" if wall_res.accepted else ""),
                "rejection_detail": (wall_res.rejection_detail or "")[:1500],
                "promoted_module": wall_res.promoted_module,
                "chosen_theorem": wall_res.chosen_theorem,
                "used_recovery": used_recovery,
                "duration_s": turn_dt,
                "total_tokens": usage.prompt_tokens + usage.completion_tokens,
                "prompt_chars": len(conversation_prompt),
                "timestamp": _now_str(),
            }
            turn_history.append(turn_rec)

            self.journal.update_live_activity({
                "state": "ACCEPTED" if wall_res.accepted else "TURN_REJECTED",
                "attempt_id": attempt_id,
                "node_id": node.node_id,
                "node_title": node.title,
                "turn": turn,
                "max_turns": max_turns,
                "role": role_used,
                "served_model": turn_served,
                "mode": mode_choice,
                "subgoals": subgoals,
                "last_idea": last_idea,
                "last_rh_bridge": last_rh_bridge,
                "last_user_docs": last_user_docs,
                "last_lean_code": lean_code[:4000],
                "python_output": py_notes[:600],
                "last_stage": wall_res.stage_reached,
                "last_rejection_code": wall_res.rejection_code or "ACCEPTED",
                "last_diagnostic": (wall_res.rejection_detail or "")[:1500],
                "promoted_module": wall_res.promoted_module,
            })

            if wall_res.accepted:
                if mode_choice == "VERIFIED_REDUCTION" and subgoals:
                    children = self.dag.mark_reduced(
                        node.node_id,
                        reduction_theorem=wall_res.chosen_theorem,
                        reduction_module=wall_res.promoted_module,
                        subgoals=subgoals,
                    )
                    created_children = [c.to_dict() for c in children]
                    self.dag.journal(
                        f"{attempt_id} {node.node_id}: INDIRGEME KABUL (+{len(children)} alt hedef, "
                        f"{wall_res.promoted_module}.{wall_res.chosen_theorem}, model={turn_served})"
                    )
                else:
                    self.dag.mark_closed(
                        node.node_id,
                        wall_res.promoted_module,
                        wall_res.chosen_theorem,
                    )
                    # OLCUT: kabul edilen kodda gercekten Mathlib lemma'si kullanildi mi?
                    # "Terfi sayisi" tek basina olcum degildir; asil olcut, motorun
                    # mevcut matematigi YENIDEN KULLANIP kullanmadigi.
                    # Siniflandirma INDEKSLE DOGRULANIR (kendi modullerimiz Mathlib sayilmaz).
                    reuse_buckets = _classify_reused_declarations(lean_code, self.mathlib_search)
                    n_mathlib = len(reuse_buckets["mathlib"])
                    n_fc = len(reuse_buckets["formal_conjectures"])
                    n_local = len(reuse_buckets["local_verified"])
                    self.dag.journal(
                        f"{attempt_id} {node.node_id}: MATHLIB REUSE "
                        f"(mathlib={n_mathlib}, formal_conjectures={n_fc}, local_verified={n_local}, "
                        f"unknown={len(reuse_buckets['unknown'])})"
                    )
                    if n_mathlib == 0:
                        self.dag.journal(
                            f"{attempt_id} {node.node_id}: MATHLIB REUSE = 0 — kabul edilen kod HAZIR "
                            f"Mathlib lemmasi kullanmadi (yeniden turetme riski)."
                        )
                    self.dag.journal(
                        f"{attempt_id} {node.node_id}: KAPANDI ({wall_res.promoted_module}.{wall_res.chosen_theorem}, "
                        f"model={turn_served})"
                    )
                    propagation_results = self.dag.propagate(self.wall)
                break

            raw_diag = wall_res.rejection_detail or wall_res.lean_output
            diag = raw_diag
            # TOKEN KORUMA: model arka arkaya derlemeye hic girmediyse (kiraciga
            # kacis kodu, statik tarama reddi vb.) denemeyi erken bitir. Boyle
            # turlerde harcanan token matematik ilerlemesi degildir.
            if str(wall_res.rejection_code or "") in _STALL_REJECTION_CODES:
                stall_streak += 1
            else:
                stall_streak = 0
            if stall_streak >= 2:
                self.dag.journal(
                    f"{attempt_id} {node.node_id}: TUR KIRILMA (2 ardisik derlemesiz red: "
                    f"{wall_res.rejection_code}) — deneme erken bitirildi, token tasarrufu."
                )
                stalled_no_lean = True
                break
            if wall_res.stage_reached == "GATE_3_LAKE_BUILD":
                expander = getattr(self.wall, "_expand_bsd_imports", None)
                compiled_code = expander(lean_code) if callable(expander) else lean_code
                diag = _format_focused_lean_error(compiled_code, raw_diag)
            if wall_res.stage_reached != "GATE_2_STATIC_SCAN":
                ec = _count_lean_errors(raw_diag)
                if ec < best_attempt_err_cnt or not best_attempt_code:
                    best_attempt_err_cnt = ec
                    best_attempt_code = lean_code
                    best_attempt_diag = diag
                    best_attempt_stage = wall_res.stage_reached

            turn_diagnosis = _diagnose_submission(
                wall_res,
                compiled_code if wall_res.stage_reached == "GATE_3_LAKE_BUILD" else lean_code,
            )
            turn_rec["diagnosis"] = turn_diagnosis
            candidate_digest = proof_body_fingerprint(
                lean_code,
                attempt_namespace=safe_ns,
                attempt_id=attempt_id,
            )
            diag_key = _diagnosis_key(turn_diagnosis)
            if diag_key and diag_key == last_diagnosis_key:
                diagnosis_block = (
                    f"=== DIAGNOSIS OF TURN {turn} (candidate digest `{candidate_digest}`) ===\n"
                    f"Same diagnosis class and location as Turn {last_diagnosis_turn}: "
                    f"{turn_diagnosis.get('class')} — the previous edit did not change it. "
                    "Do not repeat the same edit."
                )
            else:
                diagnosis_block = _format_diagnosis_block(
                    turn_diagnosis, turn=turn, candidate_digest=candidate_digest
                )
            last_diagnosis_key = diag_key
            last_diagnosis_turn = turn

            feedback_parts = [py_notes] if py_notes else []
            feedback_parts.append(
                f"SUBMISSION REJECTED AT `{wall_res.stage_reached}` ({wall_res.rejection_code}):\n{diag[:2500]}"
            )
            feedback_parts.append(diagnosis_block)
            if self.mathlib_search is not None:
                try:
                    auto_hits: list[dict[str, Any]] = []
                    seen_ml: set[tuple[str, str]] = set()
                    if wall_res.stage_reached in ("GATE_3_LAKE_BUILD", "GATE_4_KERNEL_LOCK"):
                        for h in self.mathlib_search.lookup_for_compiler_errors(raw_diag, limit=6):
                            k = (h["module"], h["full_name"])
                            if k not in seen_ml:
                                seen_ml.add(k)
                                auto_hits.append(h)
                    for q in self.mathlib_search.extract_search_queries(raw_resp):
                        if q.upper() in ("NONE", "N/A", "NA", "-"):
                            continue
                        for h in self.mathlib_search.search(
                            q,
                            limit=4,
                            sources=self.mathlib_search.IMPORTABLE_LEAN_SOURCES,
                        ):
                            k = (h["module"], h["full_name"])
                            if k not in seen_ml:
                                seen_ml.add(k)
                                auto_hits.append(h)
                    ml_feedback = self.mathlib_search.format_search_results(
                        auto_hits[:8],
                        heading="AUTO-LOOKUP MATHLIB MATCHES FOR ERRORS & QUERIES",
                    )
                    if ml_feedback:
                        feedback_parts.append(ml_feedback)

                    # API-UYDURMA (HALLUCINATION) DÜZELTMESİ: Lean "unknown identifier"
                    # dediginde motor gercek ve YAKIN bildirimleri imzalariyla verir.
                    # Deneyde gozlenen basarisizlik tam olarak bu yuzden olustu.
                    unknown_ids = _extract_unknown_identifiers(raw_diag)
                    if unknown_ids:
                        sugg: list[dict[str, Any]] = []
                        seen_sg: set[str] = set()
                        for nm in unknown_ids[:6]:
                            try:
                                for s in self.mathlib_search.suggest_similar_names(nm, limit=3):
                                    k = f"{s.get('module','')}.{s.get('full_name','')}"
                                    if k not in seen_sg:
                                        seen_sg.add(k)
                                        sugg.append(s)
                            except Exception:  # noqa: BLE001
                                continue
                        if sugg:
                            lines = [
                                "INDEX CANDIDATES FOR THE UNKNOWN NAME(S) (local Mathlib index match only — "
                                "NOT Lean-verified for this project; compile to confirm before relying on one):"
                            ]
                            for s in sugg[:3]:
                                lines.append(
                                    f"- `{s.get('full_name','')}` (module `{s.get('module','')}`): "
                                    f"`{s.get('signature','')}`"
                                )
                            feedback_parts.append("\n".join(lines))
                            self.dag.journal(
                                f"{attempt_id} {node.node_id}: INDEX CANDIDATE LOOKUP "
                                f"({len(unknown_ids)} bilinmeyen isim -> {min(len(sugg), 3)} aday, "
                                "Lean ile dogrulanmadi)"
                            )

                    rh_hits_q: list[dict[str, Any]] = []
                    seen_rh: set[tuple[str, str]] = set()
                    for rq in self.mathlib_search.extract_rh_search_queries(raw_resp):
                        if rq.upper() in ("NONE", "N/A", "NA", "-"):
                            continue
                        for h in self.mathlib_search.search_rh_grh_corpus(rq, limit=4):
                            k = (h["module"], h["full_name"])
                            if k not in seen_rh:
                                seen_rh.add(k)
                                rh_hits_q.append(h)
                    rh_feedback = self.mathlib_search.format_search_results(
                        rh_hits_q[:6],
                        heading="AUTO-LOOKUP RH/GRH CORPUS MATCHES (IDEA REFERENCE ONLY — NOT IMPORTABLE)",
                    )
                    if rh_feedback:
                        feedback_parts.append(rh_feedback)
                except Exception:
                    pass
            prior_turn_notes.append(
                f"- Turn {turn} [{role_used}/{turn_served}]: {wall_res.stage_reached} / {wall_res.rejection_code}"
            )
            latest_feedback_block = (
                f"=== YOUR PREVIOUS LEAN ATTEMPT (Turn {turn}) ===\n"
                f"```lean\n{lean_code[:4500]}\n```\n\n"
                "=== FEEDBACK FROM LEAN 4.33.1 BSD ZERO-ESCAPE WALL ===\n"
                + "\n\n".join(feedback_parts)
                + f"\n\nFix ALL errors and stay locked on `{node.node_id}` (`{node.lean_type}`). "
                "Do NOT surrender and do NOT switch to unrelated easy lemmas. Emit the FULL corrected response now:"
            )

        if not (last_res and last_res.accepted):
            self.dag.record_failed_attempt(
                node.node_id,
                lean_code=best_attempt_code or last_lean_code,
                diagnostics=best_attempt_diag or (last_res.rejection_detail if last_res else "No Lean code emitted"),
                stage=best_attempt_stage or (last_res.stage_reached if last_res else "NO_LEAN_SUBMISSION"),
                rejection_code=last_res.rejection_code if last_res else "NO_LEAN_BLOCK",
                attempt_id=attempt_id,
            )
            self.dag.journal(
                f"{attempt_id} {node.node_id}: red [{last_res.rejection_code if last_res else 'NO_LEAN_BLOCK'}] "
                f"(tur={len(turn_history)}, model={served_model})"
            )

        breakthrough_halt = bool(last_res and last_res.breakthrough_halt)
        breakthrough_dir = last_res.breakthrough_dir if last_res else ""
        for pr in propagation_results:
            if pr.breakthrough_halt:
                breakthrough_halt = True
                breakthrough_dir = pr.breakthrough_dir or breakthrough_dir

        if active_idea_ids:
            lesson_text = (
                last_idea[:300]
                if (last_res and last_res.accepted)
                else (last_res.rejection_detail if last_res else "No Lean code emitted")[:300]
            )
            self.idea_lab.record_lean_outcome(
                active_idea_ids[0],
                attempt_id=attempt_id,
                accepted=bool(last_res and last_res.accepted),
                stage=last_res.stage_reached if last_res else (
                    turn_history[-1].get("stage", "NO_LEAN_SUBMISSION") if turn_history else "NO_LEAN_SUBMISSION"
                ),
                rejection_code=last_res.rejection_code if last_res else (
                    turn_history[-1].get("rejection_code", "NO_LEAN_BLOCK") if turn_history else "NO_LEAN_BLOCK"
                ),
                lesson=lesson_text,
            )

        final_stage = last_res.stage_reached if last_res else (
            turn_history[-1].get("stage", "NO_LEAN_SUBMISSION") if turn_history else "NO_LEAN_SUBMISSION"
        )
        final_diag = ""
        if last_res is not None:
            final_diag = str(last_res.rejection_detail or last_res.lean_output or "")
        essential_error = ""
        error_count: int | None = None
        non_mathematical_reason = ""
        if last_res is None:
            non_mathematical_reason = "NO_WALL_SUBMISSION"
        elif last_res.accepted:
            non_mathematical_reason = "ACCEPTED"
        elif final_stage not in MATHEMATICAL_VERIFICATION_STAGES:
            non_mathematical_reason = f"NON_MATHEMATICAL_STAGE:{final_stage}"
        else:
            essential_error = normalize_first_lean_error(final_diag)
            if not essential_error:
                non_mathematical_reason = "NO_LEAN_ERROR_FOUND"
            else:
                error_count = _count_lean_errors(final_diag)
        submitted_body_fingerprint = proof_body_fingerprint(
            last_submitted_lean_code,
            attempt_namespace=safe_ns,
            attempt_id=attempt_id,
        )
        node_statement_digest = statement_digest(node.lean_type)
        method_basis = "normalized_proof_body" if submitted_body_fingerprint else ""
        repeat_signature = {
            "node_id": node.node_id,
            "statement_summary": re.sub(r"\s+", " ", (node.lean_type or "").strip())[:200],
            "statement_digest": node_statement_digest,
            "mode": last_gate_mode,
            "method": submitted_body_fingerprint,
            "method_basis": method_basis,
            "final_stage": final_stage,
            "essential_error": essential_error,
            "error_count": error_count,
            "is_full_attempt": bool(
                essential_error
                and submitted_body_fingerprint
                and method_basis
                and node_statement_digest
                and isinstance(error_count, int)
            ),
            "non_mathematical_reason": non_mathematical_reason,
            "worker_focus": worker_focus,
            "verified_modules": verified_modules_now,
        }

        if last_res is None:
            final_diagnosis: dict[str, Any] = {
                "class": "NO_SUBMISSION",
                "action": "No wall submission — NOT recorded as a mathematical failure.",
                "stage": final_stage,
                "rejection_code": "",
            }
        elif last_res.accepted:
            final_diagnosis = {
                "class": "ACCEPTED",
                "action": "",
                "stage": final_stage,
                "rejection_code": "",
            }
        else:
            final_diagnosis = _diagnose_submission(
                last_res, last_submitted_lean_code or best_attempt_code or ""
            )

        entry = {
            "attempt_id": attempt_id,
            "node_id": node.node_id,
            "node_title": node.title,
            "node_lean_type": node.lean_type,
            "turns_used": len(turn_history),
            "turn_history": turn_history,
            "accepted": bool(last_res and last_res.accepted),
            "stage_reached": last_res.stage_reached if last_res else (
                turn_history[-1].get("stage", "NO_LEAN_SUBMISSION") if turn_history else "NO_LEAN_SUBMISSION"
            ),
            "rejection_code": last_res.rejection_code if last_res else (
                turn_history[-1].get("rejection_code", "NO_LEAN_BLOCK") if turn_history else "NO_LEAN_BLOCK"
            ),
            "rejection_detail": (last_res.rejection_detail if last_res else (
                turn_history[-1].get("rejection_detail", "") if turn_history else "No Lean code emitted"
            ))[:1200],
            "last_idea": last_idea,
            "last_rh_bridge": last_rh_bridge,
            "last_user_docs": last_user_docs,
            "cited_user_doc_ids": cited_docs_all,
            "active_idea_ids": active_idea_ids,
            "theorems_declared": last_res.theorems_declared if last_res else [],
            "theorem_signatures": last_res.theorem_signatures if last_res else [],
            "promoted_module": last_res.promoted_module if last_res else "",
            "promoted_path": last_res.promoted_path if last_res else "",
            "claimed_target": last_res.claimed_target if last_res else node.node_id,
            "chosen_theorem": last_res.chosen_theorem if last_res else "",
            "created_children": created_children,
            "propagated_closures": [pr.claimed_target for pr in propagation_results],
            "breakthrough_dir": breakthrough_dir,
            "breakthrough_halt": breakthrough_halt,
            "lean_code_excerpt": last_lean_code[:4000],
            "raw_excerpt": last_raw_excerpt[:2000],
            "prompt_tokens": p_toks,
            "completion_tokens": c_toks,
            "total_tokens": p_toks + c_toks,
            "prompt_block_sizes": prompt_block_sizes,
            "served_model": served_model,
            "duration_s": round(time.perf_counter() - t0, 2),
            "timestamp": time.time(),
            "timestamp_str": _now_str(),
            "repeat_signature": repeat_signature,
            "repeat_limit_active": bool(active_repeat),
            "diagnosis": final_diagnosis,
        }
        self.journal.record_attempt(entry)
        return entry
