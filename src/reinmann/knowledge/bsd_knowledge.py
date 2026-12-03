"""
src/reinmann/knowledge/bsd_knowledge.py — BSD + Alpöge-Claude RH/GRH Bilgi Tabanı & Canlı Dosya Yükleme Deposu.

Bu modül iki kaynağı birleştirip BSD araştırma ajanına bağlam olarak sunar:
  1. Yerleşik RH/GRH + BSD Referans Külliyatı:
     - Projede bulunan Levent Alpöge–Claude Riemann Hipotezi & GRH kanıtı notları ve Lean 4
       ifadeleri (`alpoge-riemann-hipotezi/`, `lean-grh/grh/src/Statements.lean`, `GUIDE.md`).
     - GRH'nin kanıtlanmış olmasının BSD'ye koşulsuz etkileri (Dokchitser–Dokchitser parite
       teoremi, etkili Chebotarev, sıfırsız bölgeler) ve Alpöge kanıtındaki yeniden
       kullanılabilir teknikler (teta lift zincirleri, Kudla seesaw, Siegel–Weil değişim
       kimliği, Rallis iç çarpım → kritik L-değerleri, sonlu-seviye Selmer/Euler sistemleri,
       ürün formülü yükseklik sönümü).
  2. Canlı Kullanıcı Dosya Yükleme Deposu (`data/bsd_uploads/`):
     - Sistem 7/24 çalışırken kullanıcının Web arayüzünden yüklediği yeni makaleler, notlar,
       Lean/LaTeX/PDF/Markdown/JSON dosyaları anında metne çevrilir, indekslenir ve ajanın
       bir sonraki tur/dalgasında doğrudan bağlamına eklenir (yeniden başlatma gerekmez).

Anayasal Garanti (`INV-01`):
  - Yüklenen belgeler ve RH/GRH notları ajana bilimsel fikir/yöntem kaynağı olarak verilir;
    hiçbir harici metin Lean 4 kernel duvarını (`sorry`/`axiom` yasağı, Gate 1–7) atlayamaz.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reinmann.verify.process_guard import atomic_write_text_safe

AMS_ROOT = Path(__file__).resolve().parents[3]
IDRAK_ROOT = AMS_ROOT.parents[1]  # .../idrak
DEFAULT_UPLOADS_DIR = AMS_ROOT / "data" / "bsd_uploads"

ALLOWED_UPLOAD_EXTENSIONS: tuple[str, ...] = (
    ".md", ".txt", ".tex", ".lean", ".json", ".csv", ".py", ".pdf", ".rst", ".yaml", ".yml",
)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_filename(name: str) -> str:
    base = Path(name or "document.txt").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    if not cleaned:
        cleaned = "document.txt"
    return cleaned[:120]


def _extract_pdf_text(pdf_path: Path) -> tuple[str, str]:
    """Extracts plain text from PDF using Poppler `pdftotext` when available."""
    pdftotext_bin = shutil.which("pdftotext")
    if not pdftotext_bin:
        return "", "pdftotext bulunamadi; PDF metni cikarilamadi (ham dosya saklandi)."
    try:
        proc = subprocess.run(
            [pdftotext_bin, "-enc", "UTF-8", str(pdf_path), "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            return proc.stdout.strip(), ""
        err = (proc.stderr or "").strip()[:240]
        return "", f"pdftotext bos/hatali cikti (rc={proc.returncode}): {err}"
    except Exception as exc:  # noqa: BLE001
        return "", f"pdftotext hatasi: {exc}"


def _extract_text_from_file(path: Path) -> tuple[str, str]:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _extract_pdf_text(path)
    try:
        raw = path.read_text(encoding="utf-8")
        return raw, ""
    except UnicodeDecodeError:
        try:
            raw = path.read_text(encoding="latin-1", errors="replace")
            return raw, "UTF-8 degil; latin-1 ile okundu."
        except Exception as exc:  # noqa: BLE001
            return "", f"Dosya okunamadi: {exc}"
    except Exception as exc:  # noqa: BLE001
        return "", f"Dosya okunamadi: {exc}"


def _make_summary(text: str, max_chars: int = 360) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    joined = " ".join(lines)
    joined = re.sub(r"\s+", " ", joined).strip()
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 3] + "..."


def _tokenize_query(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-zA-Z0-9_çğıöşüÇĞİÖŞÜ]{3,}", (text or "").lower())}


@dataclass
class KnowledgeDoc:
    doc_id: str
    title: str
    filename: str
    source_kind: str  # "BUILTIN_RH_GRH" | "BUILTIN_BSD" | "USER_UPLOAD" | "USER_NOTE"
    path: str
    text_path: str = ""
    size_bytes: int = 0
    char_count: int = 0
    sha256: str = ""
    summary: str = ""
    tags: list[str] = field(default_factory=list)
    priority: str = "normal"  # "high" | "normal"
    enabled: bool = True
    uploaded_at: str = field(default_factory=_now_iso)
    extraction_warning: str = ""
    times_referenced: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# High-signal mathematical synthesis card injected in every BSD attack prompt.
CANONICAL_RH_GRH_TO_BSD_DIGEST = """=== ESTABLISHED CONTEXT: ALPÖGE–CLAUDE RH/GRH PROOF & BSD BRIDGE ===
1. **Riemann Hypothesis & GRH for Dirichlet L-functions ARE PROVED (Lean 4 kernel-verified, 0 sorry, standard axioms `[propext, Classical.choice, Quot.sound]`, stored locally in `idrak/lean-grh/` and `idrak/alpoge-riemann-hipotezi/`):**
   - `RiemannHypothesis`: all nontrivial zeros of `riemannZeta s` have `s.re = 1/2`.
   - `DirichletLNonvanishingRightOfHalf` & `DirichletLZerosOnLine`: for all moduli `N ≥ 1` and Dirichlet characters `χ`, every critical-strip zero of `L(s, χ)` lies on `Re(s) = 1/2`.
   - **Important Lean Kernel Rule**: `bsd_v1_lean` is a standalone Lean 4.33.1 project with immutable `Statement.lean` (canonical `FormalConjectures.Millennium.BSD`). You MUST NEVER introduce `axiom grh` or `sorry` — any theorem you submit MUST be proved cleanly in Lean 4.33.1 from Mathlib + `BSD.Verified.*`. Use the RH/GRH proof *techniques and mathematical roadmap* to build genuine Lean 4 proofs and verified BSD reductions!

2. **Direct Mathematical Leverage of RH/GRH for BSD:**
   - **Unconditional Parity Theorem (Dokchitser–Dokchitser):** Previously conditional on finiteness of Sha / GRH-assisted twists; parity of analytic rank `ord_{s=1} L(E, s) mod 2` equals algebraic `2^∞`-Selmer corank mod 2.
   - **Effective Chebotarev Density (now unconditional via GRH):** Gives explicit, polynomial-sized auxiliary primes for Kolyvagin/Selmer bounding, quadratic-twist selection, and local-global Galois cohomology arguments (exactly as `Lib/ClassField/Chebotarev` + `Lib/Analytic/QuadraticTwist/ZeroFreeTwist` did in `lean-grh`).
   - **Alpöge–Claude Proof Architecture Transferable to BSD (`lean-grh/grh-compact/src/New/`):**
     * *Iterated Theta Lifts & Kudla Seesaw (`Seesaw/`):* Converts indefinite unitary/orthogonal lifts into finite definite lattice CM theta-derivative sums.
     * *Siegel–Weil Exchange Identity & Rallis Inner Product Formula (`Exchange/`, `Rows/`, `Lib/Weil/CompactLift/RallisFormula`):* Expresses squared norms of theta lifts directly in terms of critical central L-values — directly parallel to Gross–Zagier height formulas!
     * *Finite-Level Selmer & Denominator Control (`Selmer/`, `Patching/`, `Lift/`):* Controls Selmer lengths & congruence denominators via Stickelberger + Kolyvagin finite-level Euler systems *without* needing the full Iwasawa Main Conjecture.
     * *Product-Formula Cancellation (`Heights/HeightLe.nonneg`, `Endgame/LongForms`):* Cancels huge common main terms `h_main` between upper (Hadamard/theta norm) and lower (product formula + twisted ratios) bounds.

3. **Exact BSD Targets & Formalization Structure in `bsd_v1_lean`:**
   - `Statement.WeakBSDAll`: `∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], WeierstrassCurve.Affine.NumberField.WeakBSD E`
     where `WeakBSD E := ∃ L : ℂ → ℂ, HasseWeil.HasMeromorphicContinuation E L ∧ meromorphicOrderAt L 1 = Module.finrank ℤ E.Point` (**100% sorry-free target!**).
   - Natural verified decomposition of `WeakBSDAll`:
     * `SEED_HASSE_WEIL_RAT`: `∃ L, HasseWeil.HasMeromorphicContinuation E L` (known theorem over ℚ via modularity!).
     * `SEED_WEAK_BSD_GIVEN_CONT`: given `HasMeromorphicContinuation E L`, `meromorphicOrderAt L 1 = Module.finrank ℤ E.Point` (splits into rank 0, rank 1 via Gross–Zagier + Kolyvagin, parity, Selmer rank bounds, rank ≥ 2 frontier).
   - `SEED_MORDELL_WEIL_FINITE` / `SEED_MORDELL_WEIL_RAT`: `Module.Finite ℤ E.Point` (known theorem; splits into weak Mordell–Weil `E(ℚ)/2E(ℚ)` finiteness + naive/canonical height descent; closing this cleans the `sorryAx` inside `formal-conjectures`'s `StrongBSD`!).
"""


class BSDKnowledgeStore:
    """Thread-safe manager for built-in RH/GRH + BSD corpus and live user-uploaded documents."""

    def __init__(
        self,
        uploads_dir: Path | None = None,
        idrak_root: Path | None = None,
    ) -> None:
        self.uploads_dir = Path(uploads_dir) if uploads_dir is not None else DEFAULT_UPLOADS_DIR
        self.idrak_root = Path(idrak_root) if idrak_root is not None else IDRAK_ROOT
        self.files_dir = self.uploads_dir / "files"
        self.extracted_dir = self.uploads_dir / "extracted"
        self.manifest_path = self.uploads_dir / "uploads_manifest.json"
        self._lock = threading.RLock()
        self._builtin_cache: dict[tuple[str, int, int], KnowledgeDoc] = {}
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.extracted_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------- built-in workspace corpus
    def _discover_builtin_docs(self) -> list[KnowledgeDoc]:
        docs: list[KnowledgeDoc] = []
        candidates: list[tuple[str, str, str, Path, list[str]]] = [
            (
                "RH_ALPOGE_NOTLAR",
                "Alpöge–Claude RH/GRH Kanıtı — 15 Adım Özeti (NOTLAR.md)",
                "BUILTIN_RH_GRH",
                self.idrak_root / "alpoge-riemann-hipotezi" / "NOTLAR.md",
                ["rh", "grh", "alpoge", "theta-lift", "seesaw", "siegel-weil"],
            ),
            (
                "RH_LEAN_NOTLAR",
                "Alpöge–Claude Lean 4 GRH Kanıt Mimarisi (LEAN-NOTLAR.md)",
                "BUILTIN_RH_GRH",
                self.idrak_root / "alpoge-riemann-hipotezi" / "LEAN-NOTLAR.md",
                ["rh", "grh", "lean4", "selmer", "rallis", "exchange", "heights"],
            ),
            (
                "RH_ALPOGE_REMARK",
                "Levent Alpöge — RH Kanıtı Üzerine Orijinal Not (alpoge-remark.txt)",
                "BUILTIN_RH_GRH",
                self.idrak_root / "alpoge-riemann-hipotezi" / "alpoge-remark.txt",
                ["rh", "grh", "alpoge", "remark", "original"],
            ),
            (
                "RH_OUTLINE_TEX",
                "Alpöge RH Kanıt Çerçevesi (rh-outline.tex)",
                "BUILTIN_RH_GRH",
                self.idrak_root / "alpoge-riemann-hipotezi" / "rh-outline.tex",
                ["rh", "grh", "alpoge", "outline", "latex", "theta-lift", "selmer"],
            ),
            (
                "RH_ZETA_PAPER_V2",
                "Alpöge RH Tam Makalesi v2 (zeta-paper_v2.tex)",
                "BUILTIN_RH_GRH",
                self.idrak_root / "alpoge-riemann-hipotezi" / "zeta-paper_v2.tex",
                ["rh", "grh", "alpoge", "paper", "latex", "l-function", "rallis"],
            ),
            (
                "RH_LEAN_STATEMENTS",
                "lean-grh/src/Statements.lean — Kanıtlı RH & GRH Teorem İfadeleri",
                "BUILTIN_RH_GRH",
                self.idrak_root / "lean-grh" / "grh" / "src" / "Statements.lean",
                ["rh", "grh", "lean4", "statements"],
            ),
            (
                "RH_LEAN_GUIDE",
                "lean-grh/GUIDE.md — GRH Lean Kanıt Rehberi ve Sözlük",
                "BUILTIN_RH_GRH",
                self.idrak_root / "lean-grh" / "grh" / "GUIDE.md",
                ["rh", "grh", "lean4", "guide"],
            ),
            (
                "RH_LEAN_INDEX",
                "lean-grh/INDEX.md — GRH Lean Modül ve Teorem İndeksi",
                "BUILTIN_RH_GRH",
                self.idrak_root / "lean-grh" / "grh" / "INDEX.md",
                ["rh", "grh", "lean4", "index", "chebotarev", "selmer"],
            ),
            (
                "RH_LEAN_CONTENTS",
                "lean-grh/CONTENTS.md — GRH Lean Kanıt İçerik Haritası",
                "BUILTIN_RH_GRH",
                self.idrak_root / "lean-grh" / "grh" / "CONTENTS.md",
                ["rh", "grh", "lean4", "contents"],
            ),
            (
                "BSD_KIMI_ROADMAP",
                "BSD Projesi Durum Haritası Görev Paketi (KIMI-GOREV-1.md)",
                "BUILTIN_BSD",
                self.idrak_root / "bsd-proje" / "KIMI-GOREV-1.md",
                ["bsd", "iwasawa", "euler-systems", "kolyvagin", "grh-impact"],
            ),
            (
                "BSD_TRANSITION_NOTE",
                "P vs NP → BSD Geçiş Kararı ve RH Dersleri",
                "BUILTIN_BSD",
                self.idrak_root / "bsd-proje" / "KARAR-PVSNP-BSD-GEÇİŞ.md",
                ["bsd", "architecture", "lessons"],
            ),
        ]
        notes_dir = self.idrak_root / "alpoge-riemann-hipotezi" / "notes"
        if notes_dir.exists():
            for p in sorted(notes_dir.glob("*.md")):
                did = "RH_NOTE_" + re.sub(r"[^A-Za-z0-9]+", "_", p.stem).upper()[:42]
                candidates.append((
                    did,
                    f"RH Katman Raporu: {p.name}",
                    "BUILTIN_RH_GRH",
                    p,
                    ["rh", "grh", "layer-report", p.stem],
                ))

        for doc_id, title, kind, path, tags in candidates:
            if not path.exists():
                continue
            try:
                st = path.stat()
                size = st.st_size
                cache_key = (str(path), st.st_mtime_ns, size)
                cached = self._builtin_cache.get(cache_key)
                if cached is not None:
                    docs.append(cached)
                    continue
                if size > 200_000:
                    with path.open("r", encoding="utf-8", errors="replace") as fh:
                        head_text = fh.read(32_768)
                    sha = hashlib.sha256(f"{size}:{st.st_mtime_ns}:{head_text[:4096]}".encode("utf-8")).hexdigest()[:16]
                    char_cnt = size
                    summary = _make_summary(head_text, 280)
                else:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
                    char_cnt = len(text)
                    summary = _make_summary(text, 280)
                doc_obj = KnowledgeDoc(
                    doc_id=doc_id,
                    title=title,
                    filename=path.name,
                    source_kind=kind,
                    path=str(path),
                    text_path=str(path),
                    size_bytes=size,
                    char_count=char_cnt,
                    sha256=sha,
                    summary=summary,
                    tags=tags,
                    priority="normal",
                    enabled=True,
                    uploaded_at="builtin",
                )
                self._builtin_cache[cache_key] = doc_obj
                docs.append(doc_obj)
            except OSError:
                continue
        return docs

    # ------------------------------------------------- user uploads persistence
    def _load_user_manifest(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.manifest_path.exists():
                return []
            try:
                raw = json.loads(self.manifest_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict) and isinstance(raw.get("documents"), list):
                    return raw["documents"]
            except Exception:
                pass
            return []

    def _save_user_manifest(self, docs: list[dict[str, Any]]) -> None:
        with self._lock:
            payload = {
                "updated_at": _now_iso(),
                "count": len(docs),
                "documents": docs,
            }
            atomic_write_text_safe(
                self.manifest_path,
                json.dumps(payload, ensure_ascii=False, indent=2),
            )

    def upload_file(
        self,
        *,
        filename: str,
        raw_bytes: bytes,
        title: str | None = None,
        tags: list[str] | None = None,
        priority: str = "high",
    ) -> KnowledgeDoc:
        """Stores a user-uploaded file, extracts text (including PDF), and indexes it immediately."""
        if not raw_bytes:
            raise ValueError("Bos dosya yuklenemez.")
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError(f"Dosya boyutu siniri asildi (maks {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")

        safe_name = _safe_filename(filename)
        ext = Path(safe_name).suffix.lower() or ".txt"
        if ext not in ALLOWED_UPLOAD_EXTENSIONS:
            raise ValueError(
                f"Desteklenmeyen dosya uzantisi '{ext}'. Desteklenenler: {', '.join(ALLOWED_UPLOAD_EXTENSIONS)}"
            )

        sha_full = hashlib.sha256(raw_bytes).hexdigest()
        ts = time.strftime("%Y%m%d_%H%M%S")
        doc_id = f"USER_{ts}_{sha_full[:8].upper()}"
        stored_path = self.files_dir / f"{doc_id}_{safe_name}"
        stored_path.write_bytes(raw_bytes)

        extracted_text, warn = _extract_text_from_file(stored_path)
        text_path = self.extracted_dir / f"{doc_id}.txt"
        atomic_write_text_safe(text_path, extracted_text)

        clean_tags = [t.strip() for t in (tags or []) if t.strip()]
        if ext.lstrip(".") not in clean_tags:
            clean_tags.append(ext.lstrip("."))
        prio = "high" if str(priority).lower() == "high" else "normal"

        doc = KnowledgeDoc(
            doc_id=doc_id,
            title=(title or "").strip() or safe_name,
            filename=safe_name,
            source_kind="USER_UPLOAD",
            path=str(stored_path),
            text_path=str(text_path),
            size_bytes=len(raw_bytes),
            char_count=len(extracted_text),
            sha256=sha_full[:16],
            summary=_make_summary(extracted_text, 320) if extracted_text else f"(Metin cikarilamadi: {warn})",
            tags=clean_tags,
            priority=prio,
            enabled=True,
            uploaded_at=_now_iso(),
            extraction_warning=warn,
            times_referenced=0,
        )

        with self._lock:
            entries = self._load_user_manifest()
            entries.insert(0, doc.to_dict())
            self._save_user_manifest(entries)
        return doc

    def add_note(
        self,
        *,
        title: str,
        content: str,
        tags: list[str] | None = None,
        priority: str = "high",
    ) -> KnowledgeDoc:
        """Creates a live user mathematical note/directive immediately visible to the agent."""
        clean_title = (title or "").strip()
        clean_content = (content or "").strip()
        if not clean_title or not clean_content:
            raise ValueError("Baslik ve icerik bos olamaz.")
        slug = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_title)[:48].strip("_") or "note"
        raw = f"# {clean_title}\n\n{clean_content}\n".encode("utf-8")
        doc = self.upload_file(
            filename=f"{slug}.md",
            raw_bytes=raw,
            title=clean_title,
            tags=list(tags or []) + ["user-note"],
            priority=priority,
        )
        with self._lock:
            entries = self._load_user_manifest()
            for item in entries:
                if item.get("doc_id") == doc.doc_id:
                    item["source_kind"] = "USER_NOTE"
                    break
            self._save_user_manifest(entries)
        doc.source_kind = "USER_NOTE"
        return doc

    def list_documents(self, include_builtin: bool = True) -> list[dict[str, Any]]:
        user_docs = self._load_user_manifest()
        if not include_builtin:
            return user_docs
        builtin = [d.to_dict() for d in self._discover_builtin_docs()]
        return user_docs + builtin

    def get_document(self, doc_id: str) -> tuple[dict[str, Any] | None, str]:
        for item in self.list_documents(include_builtin=True):
            if item.get("doc_id") == doc_id:
                tpath = Path(str(item.get("text_path") or item.get("path") or ""))
                text = ""
                if tpath.exists():
                    try:
                        text = tpath.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        text = ""
                return item, text
        return None, ""

    def toggle_document(self, doc_id: str, enabled: bool) -> dict[str, Any] | None:
        with self._lock:
            entries = self._load_user_manifest()
            updated = None
            for item in entries:
                if item.get("doc_id") == doc_id:
                    item["enabled"] = bool(enabled)
                    updated = item
                    break
            if updated is not None:
                self._save_user_manifest(entries)
            return updated

    def delete_document(self, doc_id: str) -> bool:
        with self._lock:
            entries = self._load_user_manifest()
            target = next((e for e in entries if e.get("doc_id") == doc_id), None)
            if target is None:
                return False
            for key in ("path", "text_path"):
                p = Path(str(target.get(key) or ""))
                if p.exists() and p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass
            remaining = [e for e in entries if e.get("doc_id") != doc_id]
            self._save_user_manifest(remaining)
            return True

    def record_references(self, text_response: str) -> list[str]:
        """Increments `times_referenced` for any user upload cited by filename or doc_id in agent output."""
        if not text_response:
            return []
        low = text_response.lower()
        cited: list[str] = []
        with self._lock:
            entries = self._load_user_manifest()
            changed = False
            for item in entries:
                if not item.get("enabled", True):
                    continue
                did = str(item.get("doc_id") or "")
                fname = str(item.get("filename") or "")
                title = str(item.get("title") or "")
                if (
                    (did and did.lower() in low)
                    or (fname and len(fname) >= 4 and fname.lower() in low)
                    or (title and len(title) >= 6 and title.lower() in low)
                ):
                    item["times_referenced"] = int(item.get("times_referenced") or 0) + 1
                    cited.append(did)
                    changed = True
            if changed:
                self._save_user_manifest(entries)
        return cited

    # ------------------------------------------------- live agent context builder
    def build_agent_prompt_context(
        self,
        *,
        node_title: str = "",
        node_lean_type: str = "",
        max_user_chars: int = 12000,
        max_rh_chars: int = 5500,
    ) -> str:
        """Builds fresh prompt context combining canonical RH/GRH→BSD digest, relevant RH layer excerpts,
        and ALL enabled user-uploaded documents (reloaded live from disk every turn)."""
        sections: list[str] = [CANONICAL_RH_GRH_TO_BSD_DIGEST.strip()]

        # 1. Live User-Uploaded Documents (ALWAYS fresh from disk, high-priority & NEWEST first!)
        user_entries = [e for e in self._load_user_manifest() if e.get("enabled", True)]
        if user_entries:
            high_docs = sorted(
                [e for e in user_entries if e.get("priority") == "high"],
                key=lambda e: str(e.get("uploaded_at") or ""),
                reverse=True,
            )
            norm_docs = sorted(
                [e for e in user_entries if e.get("priority") != "high"],
                key=lambda e: str(e.get("uploaded_at") or ""),
                reverse=True,
            )
            ordered_user = high_docs + norm_docs

            u_blocks: list[str] = []
            used = 0
            q_tokens = _tokenize_query(f"{node_title} {node_lean_type}")
            for item in ordered_user:
                tpath = Path(str(item.get("text_path") or item.get("path") or ""))
                if not tpath.exists():
                    continue
                try:
                    full_txt = tpath.read_text(encoding="utf-8", errors="replace").strip()
                except OSError:
                    continue
                if not full_txt:
                    continue
                budget = min(4000, max_user_chars - used)
                if budget < 300:
                    break
                excerpt = self._smart_excerpt(full_txt, q_tokens, budget)
                header = (
                    f"--- [USER DOC `{item.get('doc_id')}` | file=`{item.get('filename')}` | "
                    f"priority={item.get('priority')} | uploaded={item.get('uploaded_at')}] "
                    f"{item.get('title')} ---"
                )
                block = f"{header}\n{excerpt}"
                u_blocks.append(block)
                used += len(block)

            if u_blocks:
                sections.append(
                    "=== USER-UPLOADED RESEARCH DOCUMENTS (LIVE — READ, ANALYZE & APPLY!) ===\n"
                    "The human researcher uploaded these documents while the engine is running. "
                    "Inspect them carefully, extract any relevant BSD/elliptic-curve/L-function/RH ideas, "
                    "cite used doc IDs/filenames in `[USER_DOCS_USED]`, and formalize any usable step in Lean 4 "
                    "(without axioms or sorry):\n\n"
                    + "\n\n".join(u_blocks)
                )

        # 2. Query-relevant excerpt from built-in Alpöge RH/GRH notes
        q_tokens = _tokenize_query(f"{node_title} {node_lean_type} bsd rank selmer modular lseries height")
        builtin_docs = self._discover_builtin_docs()
        scored: list[tuple[int, KnowledgeDoc, str]] = []
        for bd in builtin_docs:
            p = Path(bd.text_path)
            if not p.exists():
                continue
            try:
                if bd.size_bytes > 200_000:
                    with p.open("r", encoding="utf-8", errors="replace") as fh:
                        txt = fh.read(60_000)
                else:
                    txt = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            doc_tokens = _tokenize_query(bd.title + " " + " ".join(bd.tags) + " " + txt[:3000])
            score = len(q_tokens & doc_tokens)
            if bd.doc_id in ("RH_LEAN_STATEMENTS", "RH_ALPOGE_NOTLAR"):
                score += 3
            scored.append((score, bd, txt))
        scored.sort(key=lambda x: -x[0])

        rh_blocks: list[str] = []
        used_rh = 0
        for _sc, bd, txt in scored[:3]:
            budget = min(2000, max_rh_chars - used_rh)
            if budget < 350:
                break
            excerpt = self._smart_excerpt(txt, q_tokens, budget)
            blk = f"--- [{bd.doc_id}] {bd.title} ---\n{excerpt}"
            rh_blocks.append(blk)
            used_rh += len(blk)
        if rh_blocks:
            sections.append(
                "=== LOCAL ALPÖGE–CLAUDE RH/GRH PROOF EXCERPTS (REFERENCE) ===\n"
                + "\n\n".join(rh_blocks)
            )

        return "\n\n".join(sections)

    @staticmethod
    def _smart_excerpt(text: str, query_tokens: set[str], max_chars: int) -> str:
        """Returns full text if it fits, else head + highest-overlap paragraphs within max_chars."""
        if len(text) <= max_chars:
            return text
        head_budget = min(max_chars // 2, 1400)
        head = text[:head_budget].rstrip()
        rest = text[head_budget:]
        if not query_tokens or (max_chars - len(head)) < 300:
            return text[: max_chars - 20].rstrip() + "\n... [truncated]"
        paras = [p.strip() for p in re.split(r"\n\s*\n", rest) if len(p.strip()) >= 40]
        ranked = sorted(
            paras,
            key=lambda p: len(query_tokens & _tokenize_query(p)),
            reverse=True,
        )
        chosen: list[str] = [head]
        used = len(head)
        for p in ranked:
            if used + len(p) + 12 > max_chars:
                rem = max_chars - used - 24
                if rem >= 160:
                    chosen.append("... " + p[:rem].rstrip() + " ...")
                break
            chosen.append(p)
            used += len(p) + 6
        return "\n\n".join(chosen)


_DEFAULT_STORE: BSDKnowledgeStore | None = None


def get_bsd_knowledge_store() -> BSDKnowledgeStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = BSDKnowledgeStore()
    return _DEFAULT_STORE
