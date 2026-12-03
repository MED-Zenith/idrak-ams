from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

_DECL_START_RE = re.compile(
    r"^(?:(?:public|protected|noncomputable|unsafe|partial|scoped|local)\s+)*"
    r"(theorem|lemma|def|abbrev|structure|class|inductive)\s+"
    r"([A-Za-z_][A-Za-z0-9_'.]*)"
)

_UNKNOWN_CONST_RE = re.compile(
    r"Unknown (?:constant|identifier)\s+[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?",
    re.IGNORECASE,
)
_FIELD_NOT_FOUND_RE = re.compile(
    r"[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?\s+is not a field of structure\s+[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?",
    re.IGNORECASE,
)
_INVALID_FIELD_RE = re.compile(
    r"Invalid field\s+[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?\s+.*?[`'\"]?([A-Za-z_][A-Za-z0-9_'.]*)[`'\"]?",
    re.IGNORECASE,
)
_SEARCH_BLOCK_RE = re.compile(
    r"\[MATHLIB_SEARCH\](.*?)(?:\[/MATHLIB_SEARCH\]|(?=\n\[[A-Z0-9_]+\]))",
    re.DOTALL | re.IGNORECASE,
)
_SEARCH_INLINE_RE = re.compile(
    r"\[MATHLIB_SEARCH\s*:\s*([^\]]+)\]",
    re.IGNORECASE,
)
_SEARCH_FIELD_RE = re.compile(
    r"(?im)^\[MATHLIB_SEARCH\]\s*:\s*(.+)$",
)
_RH_SEARCH_BLOCK_RE = re.compile(
    r"\[RH_SEARCH\](.*?)(?:\[/RH_SEARCH\]|(?=\n\[[A-Z0-9_]+\]))",
    re.DOTALL | re.IGNORECASE,
)
_RH_SEARCH_INLINE_RE = re.compile(
    r"\[RH_SEARCH\s*:\s*([^\]]+)\]",
    re.IGNORECASE,
)
_RH_SEARCH_FIELD_RE = re.compile(
    r"(?im)^\[RH_SEARCH\]\s*:\s*(.+)$",
)

_STOPWORDS = {
    "Prop",
    "Type",
    "Sort",
    "Nat",
    "Int",
    "Real",
    "Complex",
    "Rat",
    "Fin",
    "Set",
    "List",
    "Option",
    "Bool",
    "True",
    "False",
    "fun",
    "let",
    "have",
    "show",
    "by",
    "sorry",
    "forall",
    "exists",
    "noncomputable",
    "theorem",
    "lemma",
    "def",
    "import",
    "open",
    "where",
    "with",
    "from",
    "and",
    "the",
    "for",
    "not",
    "iff",
    "BSD",
    "Mathlib",
}


def _tokenize(text: str, *, split_snake: bool = True) -> list[str]:
    """Split Lean symbols and prose into clean alphanumeric search tokens.

    ONEMLI: noktali tanimlayicilar (`Module.finrank`, `Filter.EventuallyEq`)
    AYRI token olarak KORUNUR. Once nokta `text.replace(".", " ")` ile
    siliniyordu; bu, "Module.finrank"i "Module" + "finrank"a bolup
    ayirt edici ismi yok ediyordu. Arama o zaman "AddCommGroup" gibi
    genel typeclass token'ina sapiyor ve gercek lemma'lari hic bulamiyordu
    (deney: cebir dugumu icin havuzda `Module.finrank_le_of_injective` YOKTI).
    """
    if not text:
        return []
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        clean = (tok or "").strip("'")
        if len(clean) < 2 or clean in _STOPWORDS:
            return
        low = clean.lower()
        if low not in seen:
            seen.add(low)
            tokens.append(clean)

    # 1) Noktali tanimlayicilar: once bunlar (ayirt edici isimler onceliklidir)
    for m in re.finditer(r"\b([A-Za-z][A-Za-z0-9_']*(?:\.[A-Za-z][A-Za-z0-9_']*)+)\b", text):
        dotted = m.group(1)
        _add(dotted)
        if split_snake:
            tail = dotted.rsplit(".", 1)[-1]
            if tail != dotted:
                _add(tail)
            for part in dotted.split("_"):
                if len(part) >= 3:
                    _add(part)

    # 2) Duz token'lar (noktalar ayrilmis hali)
    raw = re.findall(r"[A-Za-z][A-Za-z0-9_']*", text.replace(".", " "))
    for tok in raw:
        _add(tok)
        if split_snake and "_" in tok:
            for part in tok.split("_"):
                if len(part) >= 3:
                    _add(part)
    return tokens


def _module_name_from_path(root: Path, file_path: Path, prefix: str) -> str:
    rel = file_path.relative_to(root).with_suffix("")
    parts = [prefix] + list(rel.parts)
    return ".".join(parts)


def _extract_markdown_sections(
    file_path: Path,
    *,
    module_name: str,
    source_tag: str,
) -> list[tuple[str, str, str, str, str, int, str]]:
    """Parse Markdown/text RH notes into searchable heading/chunk declarations."""
    try:
        text = file_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    lines = text.splitlines()
    if not lines:
        return []

    sections: list[tuple[int, str, list[str]]] = []
    cur_heading = file_path.stem
    cur_line = 1
    cur_body: list[str] = []

    for idx, line in enumerate(lines, start=1):
        m = re.match(r"^\s{0,3}(#{1,4})\s+(.+?)\s*$", line)
        if m:
            if any(ln.strip() for ln in cur_body):
                sections.append((cur_line, cur_heading, cur_body))
            cur_heading = re.sub(r"[`*_]+", "", m.group(2)).strip()[:100] or file_path.stem
            cur_line = idx
            cur_body = []
        else:
            cur_body.append(line)
    if any(ln.strip() for ln in cur_body) or not sections:
        sections.append((cur_line, cur_heading, cur_body))

    results: list[tuple[str, str, str, str, str, int, str]] = []
    for sec_idx, (line_no, heading, body_lines) in enumerate(sections):
        # If single giant section without headings (e.g. .txt), slice into ~60-line chunks
        if len(sections) == 1 and len(body_lines) > 80:
            for start in range(0, min(len(body_lines), 1200), 60):
                chunk = re.sub(r"\s+", " ", " ".join(body_lines[start : start + 60])).strip()
                if not chunk:
                    continue
                short_name = f"{heading}_p{start // 60 + 1}"
                full_name = f"{module_name}::{short_name}"
                results.append(
                    ("note", short_name, full_name, module_name, chunk[:360], start + 1, f"{source_tag}|{chunk[:200]}")
                )
            continue
        body_clean = re.sub(r"\s+", " ", " ".join(body_lines)).strip()
        sig = body_clean[:360] if body_clean else heading
        short_name = heading if sec_idx == 0 or not any(s[1] == heading for s in sections[:sec_idx]) else f"{heading}_{sec_idx + 1}"
        full_name = f"{module_name}::{short_name}"
        results.append(
            ("note", short_name, full_name, module_name, sig, line_no, f"{source_tag}|{body_clean[:200]}")
        )
    return results


def _extract_lean_declarations(
    file_path: Path,
    *,
    module_name: str,
    source_tag: str,
) -> list[tuple[str, str, str, str, str, int, str]]:
    """Parse Lean 4 declarations (kind, short_name, full_name, module, signature, line, doc)."""
    try:
        text = file_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    lines = text.splitlines()
    results: list[tuple[str, str, str, str, str, int, str]] = []
    ns_stack: list[str] = []
    doc_lines: list[str] = []
    in_doc = False
    i = 0
    n = len(lines)

    while i < n:
        raw_line = lines[i]
        stripped = raw_line.strip()

        # Track `/-- ... -/` docstrings right above declarations
        if in_doc:
            end_idx = stripped.find("-/")
            if end_idx != -1:
                doc_lines.append(stripped[:end_idx].strip())
                in_doc = False
            else:
                doc_lines.append(stripped)
            i += 1
            continue

        if stripped.startswith("/--"):
            doc_lines = []
            rest = stripped[3:].strip()
            end_idx = rest.find("-/")
            if end_idx != -1:
                doc_lines.append(rest[:end_idx].strip())
            else:
                if rest:
                    doc_lines.append(rest)
                in_doc = True
            i += 1
            continue

        # Simple namespace tracking (outside comment blocks)
        if stripped.startswith("namespace "):
            ns_parts = stripped[len("namespace ") :].strip().split()
            if ns_parts and not ns_parts[0].startswith("--"):
                ns_stack.append(ns_parts[0])
            doc_lines = []
            i += 1
            continue

        if stripped.startswith("end "):
            end_target = stripped[len("end ") :].strip().split()
            if end_target and ns_stack and end_target[0] == ns_stack[-1]:
                ns_stack.pop()
            doc_lines = []
            i += 1
            continue

        if not stripped or stripped.startswith("--") or stripped.startswith("@["):
            if not stripped.startswith("@[") and not stripped.startswith("--"):
                doc_lines = []
            i += 1
            continue

        if stripped.startswith("private "):
            doc_lines = []
            i += 1
            continue

        m = _DECL_START_RE.match(stripped)
        if not m:
            doc_lines = []
            i += 1
            continue

        kind = m.group(1)
        decl_name = m.group(2)
        full_name = (
            f"{'.'.join(ns_stack)}.{decl_name}"
            if ns_stack and not decl_name.startswith(ns_stack[-1] + ".")
            else decl_name
        )

        # TIPSIZ `def`ler: Lean tipi satirda yazmaz (`def MeromorphicNFAt :=`),
        # anlam GOVDEDE durur. Boyle bildirimlerde imzaya govdeyi de ekle —
        # aksi halde imza "def MeromorphicNFAt" ile kalsiyor ve arama/FTS
        # ("AnalyticAt", "meromorphicOrderAt" gibi) o baglami hic gormuyor.
        # (Olcum: 259.334 bildirimden 2.084'i bu bicimdeydi.)
        head_before_eq = stripped.split(":=", 1)[0]
        body_only_def = ":=" in stripped and ":" not in head_before_eq

        # Collect signature up to `:=`, `where`, or max 10 lines / 420 chars
        sig_parts = [stripped]
        j = i
        next_i = i + 1
        if body_only_def:
            # Govdeyi de imzaya ekle (tip satirdaki `:=` sonrasi).
            while j + 1 < n and (j - i) < 12:
                j += 1
                nxt = lines[j].strip()
                if not nxt:
                    next_i = j + 1
                    break
                if _DECL_START_RE.match(nxt):
                    # Yeni bildirim basliyor: bu satiri ATLAMA, yeniden isle.
                    next_i = j
                    break
                sig_parts.append(nxt)
                if len(" ".join(sig_parts)) >= 420:
                    next_i = j + 1
                    break
            else:
                next_i = j + 1
        elif not (
            ":=" in stripped or stripped.endswith(" where") or " where " in stripped
        ):
            # Tip satiri devam ediyor: `:=`/`where` bulana kadar topla.
            while j + 1 < n and (j - i) < 10:
                j += 1
                nxt = lines[j].strip()
                if not nxt:
                    break
                sig_parts.append(nxt)
                if ":=" in nxt or nxt.endswith(" where") or " where " in nxt:
                    break
                if len(" ".join(sig_parts)) >= 420:
                    break
            next_i = j + 1

        sig_raw = " ".join(sig_parts)
        if not body_only_def:
            for sep in (" := ", "\t:= ", " where"):
                if sep in sig_raw:
                    sig_raw = sig_raw.split(sep, 1)[0]
                    break
        if sig_raw.endswith(":="):
            sig_raw = sig_raw[:-2].strip()
        sig_clean = re.sub(r"\s+", " ", sig_raw).strip()[:360]
        doc_clean = re.sub(r"\s+", " ", " ".join(doc_lines)).strip()[:240]

        results.append(
            (kind, decl_name, full_name, module_name, sig_clean, i + 1, f"{source_tag}|{doc_clean}")
        )
        doc_lines = []
        i = next_i

    return results


class BSDMathlibSearch:
    """Fast local SQLite (FTS5 + fallback) search over Mathlib, FormalConjectures, Verified BSD, and Alpöge RH/GRH corpus."""

    SCHEMA_VERSION = "2"
    IMPORTABLE_LEAN_SOURCES: tuple[str, ...] = (
        "mathlib",
        "fc_mathlib",
        "formal_conjectures",
        "verified",
    )
    RH_GRH_REFERENCE_SOURCES: tuple[str, ...] = ("rh_grh_lean", "rh_grh_notes")

    def __init__(
        self,
        lean_dir: str | Path,
        db_path: str | Path,
        *,
        formal_conjectures_dir: str | Path | None = None,
        fc_mathlib_dir: str | Path | None = None,
        rh_grh_lean_dirs: list[tuple[str | Path, str]] | None = None,
        rh_grh_notes_dir: str | Path | None = None,
    ) -> None:
        self.lean_dir = Path(lean_dir)
        self.db_path = Path(db_path)
        self.mathlib_dir = self.lean_dir / ".lake" / "packages" / "mathlib" / "Mathlib"
        self.verified_dir = self.lean_dir / "BSD" / "Verified"

        def _find_in_parents(rel: Path) -> Path | None:
            for parent in self.lean_dir.parents:
                cand = parent / rel
                if cand.is_dir():
                    return cand
            return None

        self.formal_conjectures_dir: Path | None = (
            Path(formal_conjectures_dir)
            if formal_conjectures_dir is not None
            else _find_in_parents(Path("reference") / "formal-conjectures" / "FormalConjectures")
        )
        self.fc_mathlib_dir: Path | None = (
            Path(fc_mathlib_dir)
            if fc_mathlib_dir is not None
            else _find_in_parents(Path("reference") / "formal-conjectures" / "FormalConjecturesForMathlib")
        )
        if rh_grh_lean_dirs is not None:
            self.rh_grh_lean_dirs: list[tuple[Path, str]] = [
                (Path(p), str(pref)) for p, pref in rh_grh_lean_dirs
            ]
        else:
            found_rh: list[tuple[Path, str]] = []
            grh_main = _find_in_parents(Path("lean-grh") / "grh" / "src")
            if grh_main:
                found_rh.append((grh_main, "RH.GRH"))
            grh_compact = _find_in_parents(Path("lean-grh") / "grh-compact" / "src")
            if grh_compact:
                found_rh.append((grh_compact, "RH.Compact"))
            self.rh_grh_lean_dirs = found_rh

        self.rh_grh_notes_dir: Path | None = (
            Path(rh_grh_notes_dir)
            if rh_grh_notes_dir is not None
            else _find_in_parents(Path("alpoge-riemann-hipotezi"))
        )

        self._lock = threading.RLock()
        self._fts5_supported: bool | None = None

    def _source_roots(self) -> list[tuple[Path, str, str, str]]:
        """Returns list of `(root_dir, module_prefix, source_tag, file_mode)`."""
        roots: list[tuple[Path, str, str, str]] = []
        if self.mathlib_dir.is_dir():
            roots.append((self.mathlib_dir, "Mathlib", "mathlib", "lean"))
        if self.formal_conjectures_dir and self.formal_conjectures_dir.is_dir():
            roots.append((self.formal_conjectures_dir, "FormalConjectures", "formal_conjectures", "lean"))
        if self.fc_mathlib_dir and self.fc_mathlib_dir.is_dir():
            roots.append((self.fc_mathlib_dir, "FormalConjecturesForMathlib", "fc_mathlib", "lean"))
        for rpath, pref in self.rh_grh_lean_dirs:
            if rpath.is_dir():
                roots.append((rpath, pref, "rh_grh_lean", "lean"))
        if self.rh_grh_notes_dir and self.rh_grh_notes_dir.is_dir():
            roots.append((self.rh_grh_notes_dir, "AlpogeNotes", "rh_grh_notes", "notes"))
        return roots

    def _check_fts5(self, conn: sqlite3.Connection) -> bool:
        try:
            conn.execute("CREATE VIRTUAL TABLE temp._fts_probe USING fts5(x)")
            conn.execute("DROP TABLE temp._fts_probe")
            return True
        except sqlite3.Error:
            return False

    def ensure_index(self, *, force: bool = False) -> dict[str, Any]:
        """Ensure the local SQLite declaration index is built at SCHEMA_VERSION and return stats."""
        with self._lock:
            t0 = time.perf_counter()
            roots = self._source_roots()
            if not force and self.db_path.exists():
                try:
                    conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                    try:
                        has_meta = (
                            conn.execute(
                                "SELECT COUNT(*) FROM sqlite_master WHERE name='meta_info'"
                            ).fetchone()[0]
                            > 0
                        )
                        schema_val = (
                            conn.execute(
                                "SELECT value FROM meta_info WHERE key='schema_version'"
                            ).fetchone()
                            if has_meta
                            else None
                        )
                        if schema_val and str(schema_val[0]) == self.SCHEMA_VERSION:
                            total = conn.execute("SELECT COUNT(*) FROM decls").fetchone()[0]
                            has_fts = (
                                conn.execute(
                                    "SELECT COUNT(*) FROM sqlite_master WHERE name='decls_fts'"
                                ).fetchone()[0]
                                > 0
                            )
                            if total > 0 or not roots:
                                self._fts5_supported = has_fts
                                return {
                                    "indexed_count": int(total),
                                    "fts5_enabled": bool(has_fts),
                                    "schema_version": self.SCHEMA_VERSION,
                                    "db_path": str(self.db_path),
                                    "cached": True,
                                    "elapsed_s": round(time.perf_counter() - t0, 3),
                                }
                    finally:
                        conn.close()
                except sqlite3.Error:
                    pass

            if not roots:
                return {
                    "indexed_count": 0,
                    "fts5_enabled": False,
                    "schema_version": self.SCHEMA_VERSION,
                    "db_path": str(self.db_path),
                    "cached": False,
                    "elapsed_s": round(time.perf_counter() - t0, 3),
                }

            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_db = self.db_path.with_name(self.db_path.name + ".building")
            if tmp_db.exists():
                try:
                    tmp_db.unlink()
                except OSError:
                    pass

            rows: list[tuple[str, str, str, str, str, int, str]] = []
            counts = {
                "mathlib": 0,
                "formal_conjectures": 0,
                "fc_mathlib": 0,
                "rh_grh_lean": 0,
                "rh_grh_notes": 0,
            }
            for root, prefix, tag, mode in roots:
                if mode == "notes":
                    note_paths = [
                        p
                        for p in root.rglob("*")
                        if p.is_file() and p.suffix.lower() in (".md", ".txt")
                    ]
                    for path in note_paths:
                        mod = _module_name_from_path(root, path, prefix)
                        extracted = _extract_markdown_sections(path, module_name=mod, source_tag=tag)
                        rows.extend(extracted)
                        counts[tag] = counts.get(tag, 0) + len(extracted)
                else:
                    for path in root.rglob("*.lean"):
                        mod = _module_name_from_path(root, path, prefix)
                        extracted = _extract_lean_declarations(path, module_name=mod, source_tag=tag)
                        rows.extend(extracted)
                        counts[tag] = counts.get(tag, 0) + len(extracted)

            conn = sqlite3.connect(str(tmp_db), check_same_thread=False)
            fts5_ok = False
            try:
                fts5_ok = self._check_fts5(conn)
                self._fts5_supported = fts5_ok
                conn.execute(
                    "CREATE TABLE meta_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT INTO meta_info (key, value) VALUES ('schema_version', ?)",
                    (self.SCHEMA_VERSION,),
                )
                conn.execute(
                    """
                    CREATE TABLE decls (
                        id INTEGER PRIMARY KEY,
                        kind TEXT NOT NULL,
                        short_name TEXT NOT NULL,
                        full_name TEXT NOT NULL,
                        module TEXT NOT NULL,
                        signature TEXT NOT NULL,
                        line_no INTEGER NOT NULL,
                        meta TEXT NOT NULL
                    )
                    """
                )
                conn.executemany(
                    "INSERT INTO decls (kind, short_name, full_name, module, signature, line_no, meta) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                conn.execute("CREATE INDEX idx_decls_full_name ON decls(full_name)")
                conn.execute("CREATE INDEX idx_decls_short_name ON decls(short_name)")
                if fts5_ok:
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE decls_fts USING fts5(
                            full_name,
                            short_name,
                            module,
                            signature,
                            meta,
                            content='decls',
                            content_rowid='id',
                            tokenize="unicode61 tokenchars '_'"
                        )
                        """
                    )
                    conn.execute("INSERT INTO decls_fts(decls_fts) VALUES('rebuild')")
                conn.commit()
            finally:
                conn.close()

            os.replace(tmp_db, self.db_path)
            return {
                "indexed_count": len(rows),
                "mathlib_count": counts["mathlib"],
                "fc_count": counts["formal_conjectures"],
                "fc_mathlib_count": counts["fc_mathlib"],
                "rh_grh_lean_count": counts["rh_grh_lean"],
                "rh_grh_notes_count": counts["rh_grh_notes"],
                "fts5_enabled": fts5_ok,
                "schema_version": self.SCHEMA_VERSION,
                "db_path": str(self.db_path),
                "cached": False,
                "elapsed_s": round(time.perf_counter() - t0, 3),
            }

    def _scan_verified_matches(self, tokens: list[str], raw_query: str) -> list[dict[str, Any]]:
        if not self.verified_dir.is_dir():
            return []
        hits: list[dict[str, Any]] = []
        q_low = raw_query.strip().lower()
        low_tokens = [t.lower() for t in tokens if len(t) >= 2]
        for path in sorted(self.verified_dir.glob("*.lean")):
            mod = _module_name_from_path(self.verified_dir, path, "BSD.Verified")
            for kind, short_name, full_name, module_name, sig, line_no, meta in _extract_lean_declarations(
                path, module_name=mod, source_tag="verified"
            ):
                hay = f"{full_name} {short_name} {module_name} {sig}".lower()
                score = 0.0
                if q_low and q_low in full_name.lower():
                    score += 50.0
                matched = sum(1 for tok in low_tokens if tok in hay)
                if matched == 0 and (not q_low or q_low not in hay):
                    continue
                score += matched * 10.0 + 15.0  # Boost already-verified local BSD lemmas
                hits.append(
                    {
                        "kind": kind,
                        "short_name": short_name,
                        "full_name": full_name,
                        "module": module_name,
                        "signature": sig,
                        "line_no": line_no,
                        "source": "verified",
                        "score": score,
                    }
                )
        return hits

    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        include_verified: bool = True,
        sources: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Search local Mathlib, FormalConjectures, Verified BSD, and RH/GRH corpus declarations."""
        raw_query = (query or "").strip()
        if not raw_query:
            return []
        primary_tokens = _tokenize(raw_query, split_snake=False)
        tokens = _tokenize(raw_query, split_snake=True)
        subpart_tokens: list[str] = []
        seen_sub: set[str] = set()
        for t in tokens:
            if "_" not in t and t.lower() not in seen_sub:
                seen_sub.add(t.lower())
                subpart_tokens.append(t)

        results: list[dict[str, Any]] = []
        allowed_sources = set(sources) if sources else None

        if include_verified and (allowed_sources is None or "verified" in allowed_sources):
            results.extend(self._scan_verified_matches(tokens, raw_query))

        if self._source_roots():
            self.ensure_index()

        db_sources = (
            [s for s in allowed_sources if s != "verified"]
            if allowed_sources is not None
            else None
        )
        if self.db_path.exists() and (db_sources is None or len(db_sources) > 0):
            source_sql = ""
            source_params: list[Any] = []
            if db_sources:
                source_sql = " AND (" + " OR ".join("d.meta LIKE ?" for _ in db_sources) + ")"
                source_params = [f"{s}|%" for s in db_sources]
            direct_source_sql = source_sql.replace("d.meta", "meta")

            with self._lock:
                conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                conn.row_factory = sqlite3.Row
                try:
                    # 1) Exact or suffix match on qualified name (fast indexed lookup)
                    exact_clean = re.sub(r"[`'\"]", "", raw_query).strip()
                    if exact_clean and " " not in exact_clean:
                        for row in conn.execute(
                            f"""
                            SELECT kind, short_name, full_name, module, signature, line_no, meta
                            FROM decls
                            WHERE (full_name = ? OR short_name = ? OR full_name LIKE ?){direct_source_sql}
                            LIMIT ?
                            """,
                            (exact_clean, exact_clean, f"%.{exact_clean}", *source_params, max(limit * 2, 10)),
                        ):
                            results.append(
                                {
                                    "kind": row["kind"],
                                    "short_name": row["short_name"],
                                    "full_name": row["full_name"],
                                    "module": row["module"],
                                    "signature": row["signature"],
                                    "line_no": row["line_no"],
                                    "source": row["meta"].split("|", 1)[0],
                                    "score": 100.0 if row["full_name"] == exact_clean else 70.0,
                                }
                            )

                    has_fts = (
                        conn.execute(
                            "SELECT COUNT(*) FROM sqlite_master WHERE name='decls_fts'"
                        ).fetchone()[0]
                        > 0
                    )
                    if has_fts and tokens:
                        rows: list[Any] = []
                        tried_exprs: list[str] = []
                        if primary_tokens:
                            tried_exprs.append(" AND ".join(f'"{tok}"' for tok in primary_tokens[:6]))
                        if subpart_tokens and len(subpart_tokens) >= 2:
                            sub_and = " AND ".join(f'"{tok}"' for tok in subpart_tokens[:6])
                            if sub_and not in tried_exprs:
                                tried_exprs.append(sub_and)
                        for expr in tried_exprs:
                            found = conn.execute(
                                f"""
                                SELECT d.kind, d.short_name, d.full_name, d.module, d.signature, d.line_no, d.meta,
                                       bm25(decls_fts, 4.0, 4.0, 1.5, 2.0, 0.5) AS rank
                                FROM decls_fts
                                JOIN decls d ON d.id = decls_fts.rowid
                                WHERE decls_fts MATCH ?{source_sql}
                                ORDER BY rank
                                LIMIT ?
                                """,
                                (expr, *source_params, limit * 3),
                            ).fetchall()
                            rows.extend(found)
                            if len(rows) >= limit:
                                break
                        if len(rows) < limit and len(tokens) > 1:
                            or_expr = " OR ".join(f'"{tok}"' for tok in tokens[:8])
                            rows.extend(
                                conn.execute(
                                    f"""
                                    SELECT d.kind, d.short_name, d.full_name, d.module, d.signature, d.line_no, d.meta,
                                           bm25(decls_fts, 4.0, 4.0, 1.5, 2.0, 0.5) AS rank
                                    FROM decls_fts
                                    JOIN decls d ON d.id = decls_fts.rowid
                                    WHERE decls_fts MATCH ?{source_sql}
                                    ORDER BY rank
                                    LIMIT ?
                                    """,
                                    (or_expr, *source_params, limit * 3),
                                ).fetchall()
                            )
                        for idx_row, row in enumerate(rows):
                            results.append(
                                {
                                    "kind": row["kind"],
                                    "short_name": row["short_name"],
                                    "full_name": row["full_name"],
                                    "module": row["module"],
                                    "signature": row["signature"],
                                    "line_no": row["line_no"],
                                    "source": row["meta"].split("|", 1)[0],
                                    "score": max(1.0, 45.0 - idx_row),
                                }
                            )
                    elif tokens:
                        like_toks = subpart_tokens[:4] or tokens[:4]
                        clauses = " AND ".join(
                            ["(full_name LIKE ? OR signature LIKE ?)"] * len(like_toks)
                        )
                        params: list[Any] = []
                        for tok in like_toks:
                            pat = f"%{tok}%"
                            params.extend([pat, pat])
                        params.extend(source_params)
                        params.append(limit * 2)
                        for idx_row, row in enumerate(
                            conn.execute(
                                f"SELECT kind, short_name, full_name, module, signature, line_no, meta FROM decls WHERE ({clauses}){direct_source_sql} LIMIT ?",
                                params,
                            )
                        ):
                            results.append(
                                {
                                    "kind": row["kind"],
                                    "short_name": row["short_name"],
                                    "full_name": row["full_name"],
                                    "module": row["module"],
                                    "signature": row["signature"],
                                    "line_no": row["line_no"],
                                    "source": row["meta"].split("|", 1)[0],
                                    "score": max(1.0, 40.0 - idx_row),
                                }
                            )
                finally:
                    conn.close()

        # Deduplicate keeping highest score
        dedup: dict[tuple[str, str], dict[str, Any]] = {}
        for item in results:
            if allowed_sources is not None and item.get("source") not in allowed_sources:
                continue
            key = (item["module"], item["full_name"])
            prev = dedup.get(key)
            if prev is None or float(item["score"]) > float(prev["score"]):
                dedup[key] = item

        ranked = sorted(dedup.values(), key=lambda r: (-float(r["score"]), r["full_name"]))
        return ranked[:limit]

    def suggest_similar_names(self, unknown: str, *, limit: int = 4) -> list[dict[str, Any]]:
        """`Unknown identifier` hatası için indeksteki EN YAKIN GERÇEK bildirimleri önerir.

        Motorun en sık görülen hatası: Mathlib'de OLMAYAN bir lemma adı uydurmak
        (örn. `toMeromorphicNFAt_eq_nhdsNE`, `meromorphicOrderAt_toMeromorphicNFAt`).
        Lean "unknown identifier" dediğinde, bu fonksiyon gerçek ve benzer adları
        imzalarıyla birlikte döndürür; motor bunu modele "PROBABLE CORRECT NAME"
        olarak geri besler.
        """
        raw = (unknown or "").strip()
        if not raw:
            return []
        tail = raw.split(".")[-1]
        if len(tail) < 4:
            return []
        parts = [p for p in re.split(r"[_\.]", tail) if len(p) >= 3]
        if not parts:
            parts = [tail[:6]]

        candidates: dict[str, dict[str, Any]] = {}
        if self.db_path.exists():
            with self._lock:
                conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                conn.row_factory = sqlite3.Row
                try:
                    where = " OR ".join("short_name LIKE ?" for _ in parts)
                    rows = conn.execute(
                        f"SELECT full_name, short_name, module, signature, meta FROM decls "
                        f"WHERE {where} LIMIT 400",
                        [f"%{p}%" for p in parts],
                    ).fetchall()
                except sqlite3.Error:
                    rows = []
                finally:
                    conn.close()
            for r in rows:
                meta = str(r["meta"] or "")
                source = meta.split("|", 1)[0] if meta else ""
                if source not in ("mathlib", "formal_conjectures", "fc_mathlib"):
                    continue
                key = str(r["full_name"])
                candidates[key] = {
                    "full_name": key,
                    "short_name": str(r["short_name"] or ""),
                    "module": str(r["module"] or ""),
                    "signature": str(r["signature"] or "")[:220],
                    "source": source,
                }

        if not candidates:
            return []

        from difflib import SequenceMatcher

        # Uydurulmus adin parcalarini NADIRLIK agirliklariyla degerlendir:
        # `finrank_le_of_injective` icin ayirt edici parca "finrank"tir
        # ("le"/"of"/"injective" yuzlerce lemma'da gecer).
        part_df: dict[str, int] = {}
        if self.db_path.exists():
            with self._lock:
                conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                try:
                    for part in parts:
                        try:
                            part_df[part] = int(
                                conn.execute(
                                    "SELECT COUNT(*) FROM decls WHERE short_name LIKE ? OR full_name LIKE ?",
                                    (f"%{part}%", f"%{part}%"),
                                ).fetchone()[0]
                                or 0
                            )
                        except sqlite3.Error:
                            part_df[part] = 0
                finally:
                    conn.close()
        total_w = sum(1.0 / (1.0 + (float(part_df.get(p, 500)) ** 0.5)) for p in parts) or 1.0

        def _score(item: dict[str, Any]) -> float:
            name = str(item["short_name"])
            ratio = SequenceMatcher(None, tail, name).ratio()
            tokens_hit = sum(1 for p in parts if p in name)
            prefix = 0
            for a, b in zip(tail, name):
                if a != b:
                    break
                prefix += 1
            rare_hit = sum(
                1.0 / (1.0 + (float(part_df.get(p, 500)) ** 0.5))
                for p in parts
                if p in name
            )
            return ratio * 2.0 + 0.35 * tokens_hit + 0.02 * prefix + 2.5 * (rare_hit / total_w)

        ranked = sorted(candidates.values(), key=_score, reverse=True)
        out: list[dict[str, Any]] = []
        for item in ranked:
            if _score(item) < 0.85:
                continue
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def lookup_for_compiler_errors(self, diagnostic: str, *, limit: int = 8) -> list[dict[str, Any]]:
        """Extract broken symbol/field names from Lean compiler output and look up close importable matches."""
        if not diagnostic:
            return []
        queries: list[str] = []
        for match in _UNKNOWN_CONST_RE.finditer(diagnostic):
            sym = match.group(1)
            queries.append(sym)
            tail = sym.split(".")[-1]
            if "_" in tail or "." in sym:
                queries.append(f"{sym.replace('.', ' ').replace('_', ' ')}")
        for match in _FIELD_NOT_FOUND_RE.finditer(diagnostic):
            field_name, struct_name = match.group(1), match.group(2)
            queries.append(f"{struct_name} {field_name}")
            queries.append(field_name)
        for match in _INVALID_FIELD_RE.finditer(diagnostic):
            queries.append(f"{match.group(2)} {match.group(1)}")

        seen_q: set[str] = set()
        merged: list[dict[str, Any]] = []
        seen_res: set[tuple[str, str]] = set()
        for q in queries:
            qn = q.strip()
            if not qn or qn in seen_q:
                continue
            seen_q.add(qn)
            for item in self.search(qn, limit=4, sources=self.IMPORTABLE_LEAN_SOURCES):
                key = (item["module"], item["full_name"])
                if key not in seen_res:
                    seen_res.add(key)
                    merged.append(item)
                if len(merged) >= limit:
                    return merged
        return merged[:limit]

    def _candidate_queries(self, primary: list[str], tokens: list[str]) -> list[str]:
        """Build progressively broader search queries for a DAG target Lean type.

        Siralama amaci: en ayirt edici isim-teknik token once denenir; boylece
        `meromorphicOrderAt_eq_int_iff` gibi Mathlib lemma'lari on plana cikar.
        Ilk bos sorguda DURULMAZ: birden cok sorgu birlestirilip konsensus
        puanlamasi yapilir (bkz. _merge_scored).
        """
        seen: set[str] = set()
        queries: list[str] = []

        def _add(q: str) -> None:
            q = q.strip()
            if q and q not in seen:
                seen.add(q)
                queries.append(q)

        distinct = [t for t in primary if t]
        # Ayirt edici token CIFTLERI: dogru lemma genelde iki ozgun terimi birlikte
        # icerir (orn. `meromorphicOrderAt` + `AnalyticAt` -> meromorphicOrderAt_eq_int_iff).
        for i in range(min(len(distinct), 7)):
            for j in range(i + 1, min(len(distinct), 7)):
                _add(f"{distinct[i]} {distinct[j]}")
        # Ucluler ve genis sorgular
        for n in (3, 4, 5, 6):
            _add(" ".join(distinct[:n]))
        if distinct:
            _add(distinct[0])
        _add(" ".join(tokens[:6]))
        return [q for q in queries if q]

    def _token_df_batch(self, tokens: list[str]) -> dict[str, int]:
        """Document frequency for candidate tokens (rarity signal)."""
        if not tokens or not self.db_path.exists():
            return {}
        df: dict[str, int] = {}
        try:
            with self._lock:
                conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                try:
                    for tok in tokens[:24]:
                        try:
                            n = conn.execute(
                                "SELECT COUNT(*) FROM decls WHERE full_name LIKE ? OR short_name LIKE ? "
                                "OR signature LIKE ?",
                                (f"%{tok}%", f"%{tok}%", f"%{tok}%"),
                            ).fetchone()[0]
                        except sqlite3.Error:
                            n = 0
                        df[tok] = int(n or 0)
                finally:
                    conn.close()
        except Exception:  # noqa: BLE001
            return {}
        return df

    def _goal_overlap_score(self, hit: dict[str, Any], goal_tokens: list[str]) -> float:
        """How many of the goal's distinctive identifiers appear in the candidate.

        Bu olcut, matematiksel olarak ayni seyi soyleyen ama adi farkli olan
        lemma'lari (orn. `meromorphicOrderAt_eq_int_iff`) on plana cikarir: onlar
        hedefin ifadesindeki token'lari imzalarinda tasir.
        """
        blob = " ".join(
            str(hit.get(k) or "")
            for k in ("short_name", "full_name", "signature", "module")
        ).lower()
        if not blob:
            return 0.0
        score = 0.0
        for tok in goal_tokens:
            t = tok.lower()
            if len(t) < 4:
                continue
            if t in blob:
                score += 1.0
        return score

    def _merge_scored(
        self,
        per_query: list[list[dict[str, Any]]],
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Merge multi-query results with consensus scoring.

        Bir lemma birden cok ayirt edici token-ciftinde geciyorsa guven skoru artar.
        Boylece `meromorphicOrderAt_eq_int_iff` gibi tek bir sorguda 5. sırada kalan
        lemma, konsensus puaniyla one cikar.
        """
        scores: dict[str, float] = {}
        merged: dict[str, dict[str, Any]] = {}
        for hits in per_query:
            for rank, h in enumerate(hits):
                key = str(h.get("full_name") or h.get("short_name") or h.get("signature"))
                merged.setdefault(key, h)
                scores[key] = scores.get(key, 0.0) + 1.0 / (1.0 + rank * 0.15)
        ranked = sorted(
            merged.values(),
            key=lambda h: -scores.get(
                str(h.get("full_name") or h.get("short_name") or h.get("signature")), 0.0
            ),
        )
        for h in ranked:
            h = dict(h)
            h["consensus_score"] = round(
                scores.get(str(h.get("full_name") or h.get("short_name") or h.get("signature")), 0.0), 3
            )
        return ranked[:limit]

    def lookup_decl_names(self, names: list[str]) -> dict[str, dict[str, Any]]:
        """Toplu bildirim dogrulama: verilen isimleri indekste arar.

        Kullanici kodunda lemma'lar genelde niteliksiz yazilir (`meromorphicOrderAt_eq_int_iff`),
        bu yuzden hem `full_name` hem `short_name` eslesmesi denenir. Ciktida
        `source` (mathlib / formal_conjectures / ...), `module` ve `full_name` verilir.
        Boylece "Mathlib lemma kullanimi" olcutu gercekten dogrulanabilir olur.
        """
        clean = [n for n in {str(x).strip() for x in names} if n]
        if not clean or not self.db_path.exists():
            return {}
        found: dict[str, dict[str, Any]] = {}
        chunk = 400
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                for i in range(0, len(clean), chunk):
                    part = clean[i : i + chunk]
                    marks = ",".join("?" for _ in part)
                    rows = conn.execute(
                        f"SELECT full_name, short_name, module, signature, meta FROM decls WHERE full_name IN ({marks})",
                        part,
                    ).fetchall()
                    for r in rows:
                        meta = str(r["meta"] or "")
                        source = meta.split("|", 1)[0] if meta else ""
                        found[str(r["full_name"])] = {
                            "full_name": str(r["full_name"]),
                            "short_name": str(r["short_name"] or ""),
                            "module": str(r["module"] or ""),
                            "source": source,
                        }
                    missing = [n for n in part if n not in found]
                    if missing:
                        # LIKE + ESCAPE: buyuk/kucuk harf duyarsiz ESLESME (SQLite'ta
                        # `=` metin karsilastirmasinda buyuk/kucuk harf duyarlidir;
                        # `weakBSD` ile `WeakBSD` eslesmiyordu).
                        def _like(n: str) -> str:
                            return n.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

                        where = " OR ".join("short_name LIKE ? ESCAPE '\\'" for _ in missing)
                        rows2 = conn.execute(
                            f"SELECT full_name, short_name, module, signature, meta FROM decls WHERE {where}",
                            [f"{_like(n)}" for n in missing],
                        ).fetchall()
                        for r in rows2:
                            meta = str(r["meta"] or "")
                            source = meta.split("|", 1)[0] if meta else ""
                            key = str(r["short_name"] or r["full_name"])
                            found.setdefault(
                                key,
                                {
                                    "full_name": str(r["full_name"]),
                                    "short_name": str(r["short_name"] or ""),
                                    "module": str(r["module"] or ""),
                                    "signature": str(r["signature"] or "")[:220],
                                    "source": source,
                                },
                            )
            finally:
                conn.close()
        return found

    def _identifier_expansion_hits(
        self,
        identifiers: list[str],
        *,
        df: dict[str, int] | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        """Hedef ifadedeki tanimlayicilardan Mathlib lemma adaylarini genisletir.

        BM25, hedefteki `Filter.EventuallyEq` gibi NAMESPACE on ekine takilip
        ilgisiz lemma'lari one cikarir. Burada hedefin **kendi tanimlayicilari**
        (`meromorphicOrderAt`, `iteratedDeriv`, `finrank`, ...) birer aile
        basligi olarak kullanilir: `short_name`/`full_name` icinde o token'i
        tasiyan gercek bildirimler toplanir ve NADIRLIK (document frequency)
        agirlikli puanla siralanir.

        Boylece `meromorphicOrderAt_eq_int_iff` gibi hedefin YAPISINI tasyan
        lemma'lar havuzun tepesine cikar.
        """
        if not identifiers or not self.db_path.exists():
            return []
        df = df or {}
        rows: dict[str, dict[str, Any]] = {}
        for ident in identifiers[:8]:
            try:
                with self._lock:
                    conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
                    conn.row_factory = sqlite3.Row
                    try:
                        found = conn.execute(
                            "SELECT kind, short_name, full_name, module, signature, line_no, meta "
                            "FROM decls WHERE (short_name LIKE ? OR full_name LIKE ?) "
                            "AND (meta LIKE 'mathlib|%' OR meta LIKE 'formal_conjectures|%' "
                            "OR meta LIKE 'fc_mathlib|%') LIMIT 250",
                            (f"%{ident}%", f"%{ident}%"),
                        ).fetchall()
                    finally:
                        conn.close()
            except sqlite3.Error:
                found = []
            for r in found:
                meta = str(r["meta"] or "")
                key = str(r["full_name"])
                if key in rows:
                    continue
                rows[key] = {
                    "kind": str(r["kind"] or ""),
                    "short_name": str(r["short_name"] or ""),
                    "full_name": key,
                    "module": str(r["module"] or ""),
                    "signature": str(r["signature"] or ""),
                    "line_no": int(r["line_no"] or 0),
                    "source": meta.split("|", 1)[0] if meta else "",
                    "score": 0.0,
                    "expansion_score": 0.0,
                }
        if not rows:
            return []

        def _w(tok: str) -> float:
            d = float(df.get(tok, 500))
            return 1.0 / (1.0 + (d ** 0.25))

        ident_weights = {i: _w(i) for i in identifiers[:8]}
        ident_list = list(ident_weights.keys())
        for row in rows.values():
            name_blob = f"{row['short_name']} {row['full_name']}".lower()
            sig_blob = (row["signature"] or "").lower()
            # SIRALAMA ISTATISTIGI: bir lemma'nin ADI degil, IFADESI (statement)
            # hedefin sembollerini tasiyorsa uygulanabilirdir. Bu yuzden agirlik
            # imza uzerinde; ad sadece "aday havuza girsin" icin (recall) kullanilir.
            s = 0.0
            for ident, w in ident_weights.items():
                il = ident.lower()
                if il in sig_blob:
                    s += 2.0 * w
                elif il in name_blob:
                    s += 0.5 * w
            # Birliktelik (co-occurrence) bonusu: imzada iki hedef sembolu birden
            # gecen lemma (orn. `meromorphicOrderAt` + `AnalyticAt`) en guclu adaydir.
            for i in range(len(ident_list)):
                for j in range(i + 1, len(ident_list)):
                    a, b = ident_list[i].lower(), ident_list[j].lower()
                    if a in sig_blob and b in sig_blob:
                        s += 1.5 * min(ident_weights[ident_list[i]], ident_weights[ident_list[j]])
            row["expansion_score"] = s
        ranked = sorted(rows.values(), key=lambda r: -float(r["expansion_score"]))
        return [r for r in ranked if float(r["expansion_score"]) > 0][:limit]

    def lookup_for_target_type(
        self,
        lean_type: str,
        module_name: str = "",
        *,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Auto-fetch relevant local importable Mathlib & Verified declarations for a DAG target Lean type.

        Kaynak onceligi: Mathlib > formal_conjectures > fc_mathlib > verified.
        Motorun kendi Verified modulleri (onceki dalgalarin plumbing teoremleri) varsayilan
        olarak %80+ yer kapliyordu ve model gercek Mathlib lemma'larini hic gormuyordu.
        Bu yuzden `verified` kaynagi ayrica ve azaltilmis limit ile, en sona eklenir.
        """
        # `_root_.` oneki Lean'in kok ad alani; arama icin anlamli degil ve
        # "root" kelimesini aramaya katarak alakasiz sonuclari one cikariyordu.
        lean_type = re.sub(r"\b_root_\.", " ", lean_type or "")
        tokens = _tokenize(lean_type)
        # Kok dugumlerin tipi tek bir tanimlayicidir (`_root_.Statement.WeakBSDAll`).
        # Bu durumda arama bos kalir; ifadenin KENDI imzasini cozup onun
        # sembolleriyle arama yapariz.
        bare = lean_type.strip()
        if re.fullmatch(r"[_A-Za-z0-9'.]+", bare) and "." in bare:
            resolved = None
            try:
                resolved = self.lookup_decl_names([bare]).get(bare)
                if resolved is None:
                    # Kok dugumlerde tip yerel bir tanimdir (`Statement.WeakBSDAll`)
                    # ve indekste bulunmaz; kanonik karsiligi arayalim
                    # (`WeierstrassCurve.Affine.NumberField.WeakBSD`).
                    tail = bare.rsplit(".", 1)[-1]
                    for alt in (tail[:-3] if tail.endswith("All") else tail, tail):
                        if not alt:
                            continue
                        hit = self.lookup_decl_names([alt]).get(alt)
                        if hit:
                            resolved = hit
                            break
            except Exception:  # noqa: BLE001
                resolved = None
            if resolved and resolved.get("signature"):
                lean_type = f"{bare} {resolved['signature']}"
                tokens = _tokenize(lean_type)
        if len(tokens) < 3 and module_name:
            for tok in _tokenize(module_name.replace("_", " ")):
                if tok not in tokens:
                    tokens.append(tok)
        if not tokens:
            return []

        # Once isim-teknik token'lar: `meromorphicOrderAt_eq_int_iff` gibi bir lemma adi
        # icinde "eq_int_iff" parcalari kritik. Kesilmeden korunur.
        raw_tokens = _tokenize(lean_type, split_snake=False)
        # Ucuz bir "ozgunluk" sirasi: daha uzun/tekil token'lar daha ayirt edicidir.
        distinctive = [t for t in raw_tokens if (len(t) >= 6 and "_" in t) or len(t) >= 9]

        # Ayirt edici token'lar: daha nadir (dokuman frekansi dusuk) olanlar daha
        # degerli. DF hesapla ve nadire gore sirala.
        df = self._token_df_batch(distinctive)
        distinct = sorted(
            [t for t in distinctive if t],
            key=lambda t: (df.get(t, 10**6), -len(t)),
        )

        goal_tokens = [t for t in raw_tokens if len(t) >= 4]
        # Hedefin KENDI tanimlayicilari (aile basligi olarak kullanilacak):
        # `meromorphicOrderAt`, `iteratedDeriv`, `Module.finrank`, ...
        goal_identifiers = [
            t for t in raw_tokens
            if (len(t) >= 6 and ("_" in t or "." in t)) or len(t) >= 9
        ]
        results: list[dict[str, Any]] = []
        candidate_queries = self._candidate_queries(distinct, tokens)
        for source in ("mathlib", "formal_conjectures", "fc_mathlib"):
            per_query: list[list[dict[str, Any]]] = []
            # ESKI DAVRANIS: "ilk bos olmayan sorgu kazanir" -> havuz tek bir
            # (nadir ama yanlis) token'a sapip gercek lemma'lari gizliyordu.
            # YENI: birkok ayirt edici sorgunun sonuclari KONSENSUS ile birlestirilir.
            for query in candidate_queries[:8]:
                hits = self.search(query, limit=max(limit, 8), sources=(source,))
                if hits:
                    per_query.append(hits)
            if not per_query:
                continue
            merged = self._merge_scored(per_query, limit=max(limit * 3, 24))
            # Hedef-tanimlayici genisletmesi: `meromorphicOrderAt` / `finrank` gibi
            # aile basliklarindan dogrudan aday toplama.
            try:
                expansion = self._identifier_expansion_hits(
                    goal_identifiers, df=df, limit=max(limit * 2, 16)
                )
            except Exception:  # noqa: BLE001
                expansion = []
            if expansion:
                known = {str(h.get("full_name")) for h in merged}
                for h in expansion:
                    if str(h.get("full_name")) not in known:
                        merged.append(h)

            def _combined_rank(h: dict[str, Any]) -> float:
                blob = " ".join(
                    str(h.get(k) or "") for k in ("short_name", "full_name", "signature")
                ).lower()
                s = 0.0
                # 1) HEDEFIN NADIR TANIMLAYICILARI (asil matematiksel iliski)
                for ident in goal_identifiers[:10]:
                    w = 1.0 / (1.0 + (float(df.get(ident, 500)) ** 0.25))
                    if ident.lower() in blob:
                        s += 2.5 * w
                # 2) Genel hedef-token ortusmesi (dusuk agirlik)
                s += 0.25 * self._goal_overlap_score(h, goal_tokens)
                # 3) Coklu sorgu konsensusu
                s += 1.0 * float(h.get("consensus_score") or 0.0)
                # 4) Tanimlayici genisletme puani
                s += 1.2 * float(h.get("expansion_score") or 0.0)
                # 5) BM25 tabanli ham sira puani
                s += 0.05 * float(h.get("score") or 0.0)
                return s

            ranked = sorted(merged, key=lambda h: -_combined_rank(h))
            for h in ranked:
                h["rank_score"] = round(_combined_rank(h), 4)
            results = ranked[:limit]
            if len(results) >= limit:
                break
        if not results:
            query = " ".join(tokens[:6])
            results.extend(self.search(query, limit=limit, sources=("mathlib", "formal_conjectures", "fc_mathlib")))

        # Verified moduller en sona, kucultulmus limit ile eklenir (kendi eserimizi
        # Mathlib yerine gormeyelim ama tamamen de gorunmesin).
        verified_hits = self._scan_verified_matches(tokens, " ".join(distinct[:6] or tokens[:6]))
        if verified_hits:
            results.extend(verified_hits[: max(2, limit // 3)])

        return results[:limit]

    def search_rh_grh_corpus(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
        """Search indexed Alpöge–Claude RH/GRH Lean proofs and Markdown/text notes."""
        return self.search(
            query,
            limit=limit,
            include_verified=False,
            sources=self.RH_GRH_REFERENCE_SOURCES,
        )

    def lookup_rh_grh_for_node(
        self,
        lean_type: str,
        title: str = "",
        *,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        """Retrieve technique-relevant RH/GRH corpus lemmas & notes for a BSD DAG node."""
        nid_hint = "RallisFormula Seesaw Theta Chebotarev Selmer height meromorphic continuation"
        tokens = _tokenize(f"{lean_type} {title}")
        base_tokens = [t for t in tokens if len(t) >= 3][:4]
        for fallback_tok in _tokenize(nid_hint):
            if fallback_tok not in base_tokens and len(base_tokens) < 7:
                base_tokens.append(fallback_tok)
        if not base_tokens:
            return []
        return self.search_rh_grh_corpus(" ".join(base_tokens), limit=limit)

    @staticmethod
    def _extract_tagged_queries(
        response_text: str,
        block_re: re.Pattern[str],
        inline_re: re.Pattern[str],
        field_re: re.Pattern[str],
    ) -> list[str]:
        queries: list[str] = []
        seen: set[str] = set()
        for match in block_re.finditer(response_text or ""):
            for line in match.group(1).splitlines():
                cleaned = re.sub(r"^[-*0-9.)\s]+", "", line).strip()
                if cleaned and cleaned.lower() not in seen:
                    seen.add(cleaned.lower())
                    queries.append(cleaned)
        for match in inline_re.finditer(response_text or ""):
            cleaned = match.group(1).strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                queries.append(cleaned)
        for match in field_re.finditer(response_text or ""):
            cleaned = match.group(1).strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                queries.append(cleaned)
        return queries[:4]

    @classmethod
    def extract_search_queries(cls, response_text: str) -> list[str]:
        """Extract [MATHLIB_SEARCH] queries from an LLM response."""
        return cls._extract_tagged_queries(
            response_text, _SEARCH_BLOCK_RE, _SEARCH_INLINE_RE, _SEARCH_FIELD_RE
        )

    @classmethod
    def extract_rh_search_queries(cls, response_text: str) -> list[str]:
        """Extract [RH_SEARCH] queries from an LLM response."""
        return cls._extract_tagged_queries(
            response_text, _RH_SEARCH_BLOCK_RE, _RH_SEARCH_INLINE_RE, _RH_SEARCH_FIELD_RE
        )

    @staticmethod
    def format_search_results(
        results: list[dict[str, Any]],
        *,
        heading: str = "LOCAL MATHLIB & VERIFIED DECLARATIONS",
    ) -> str:
        """Format search hits concisely for injection into Lean repair/synthesis prompts."""
        if not results:
            return ""
        lines = [f"{heading} (exact identifiers from local Mathlib 4.33.1 / BSD.Verified):"]
        for item in results:
            lines.append(
                f"- `{item['full_name']}` ({item['kind']}, in `{item['module']}` L{item['line_no']}): "
                f"`{item['signature'][:220]}`"
            )
        return "\n".join(lines)
