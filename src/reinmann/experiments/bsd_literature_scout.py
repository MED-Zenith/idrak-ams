"""
src/reinmann/experiments/bsd_literature_scout.py — Autonomous External Literature Scout.

Periodically (and on-demand via the Web Console) queries live scholarly APIs
(OpenAlex, Crossref, and optional arXiv fallback with automatic cooldown on 403/429)
for open/blocked BSD DAG nodes, caches paper metadata + abstracts persistently
in JSON, and builds concise prompt context so `R:HYPOTHESIS_SYNTHESIZER` and
`R:MATHEMATICIAN` can cross-link published BSD / Iwasawa / Heegner / p-adic
theorems with the local Alpöge–Claude RH/GRH proof corpus.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reinmann.verify.process_guard import atomic_write_text_safe

_USER_AGENT = "IDRAK-BSD-ResearchScout/1.0 (mailto:research@example.org)"
_STOPWORDS = {
    "forall", "exists", "theorem", "lemma", "weak", "bsd", "prop", "type",
    "aff", "affine", "curve", "iselliptic", "module", "finite", "point",
    "rank", "finrank", "int", "rat", "real", "complex", "node", "step",
    "given", "with", "and", "the", "for", "from", "into", "over", "via",
    "seeded", "cekirdegi", "verildiginde", "devami",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_text(text: str) -> str:
    if not text:
        return ""
    stripped = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", stripped).strip()


def _reconstruct_openalex_abstract(inv: dict[str, list[int]] | None) -> str:
    if not isinstance(inv, dict) or not inv:
        return ""
    max_pos = -1
    for positions in inv.values():
        if isinstance(positions, list) and positions:
            local_max = max(int(p) for p in positions)
            if local_max > max_pos:
                max_pos = local_max
    if max_pos < 0 or max_pos > 4000:
        return ""
    words = [""] * (max_pos + 1)
    for word, positions in inv.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            idx = int(pos)
            if 0 <= idx <= max_pos:
                words[idx] = word
    return _clean_text(" ".join(w for w in words if w))


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (title or "").lower())


def _tokenize_kw(text: str) -> set[str]:
    return {
        t.lower()
        for t in re.findall(r"[A-Za-z0-9_]{3,}", text or "")
        if t.lower() not in _STOPWORDS
    }


@dataclass
class ScoutedPaper:
    paper_id: str
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    source: str = "openalex"  # "openalex" | "crossref" | "arxiv"
    venue: str = ""
    doi: str = ""
    url: str = ""
    cited_by_count: int = 0
    abstract: str = ""
    queries_matched: list[str] = field(default_factory=list)
    node_ids: list[str] = field(default_factory=list)
    fetched_at: str = field(default_factory=_now_iso)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ScoutedPaper:
        known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BSDLiteratureScout:
    """Thread-safe autonomous academic literature scout with persistent JSON cache."""

    def __init__(
        self,
        cache_path: str | Path,
        *,
        request_timeout: float = 12.0,
        arxiv_cooldown_s: int = 1800,
    ) -> None:
        self.cache_path = Path(cache_path)
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.request_timeout = float(request_timeout)
        self.arxiv_cooldown_s = int(arxiv_cooldown_s)
        self._lock = threading.RLock()
        self._provider_cooldowns: dict[str, float] = {}
        self.papers: dict[str, ScoutedPaper] = {}
        self.node_last_scout: dict[str, float] = {}
        self.query_last_scout: dict[str, float] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            if not self.cache_path.exists():
                return
            try:
                raw = json.loads(self.cache_path.read_text(encoding="utf-8-sig"))
            except Exception:
                return
            if not isinstance(raw, dict):
                return
            papers_raw = raw.get("papers") or {}
            if isinstance(papers_raw, dict):
                loaded: dict[str, ScoutedPaper] = {}
                for pid, item in papers_raw.items():
                    if isinstance(item, dict) and item.get("title"):
                        loaded[str(pid)] = ScoutedPaper.from_dict(item)
                self.papers = loaded
            nl = raw.get("node_last_scout") or {}
            if isinstance(nl, dict):
                self.node_last_scout = {str(k): float(v) for k, v in nl.items()}
            ql = raw.get("query_last_scout") or {}
            if isinstance(ql, dict):
                self.query_last_scout = {str(k): float(v) for k, v in ql.items()}

    def save(self) -> None:
        with self._lock:
            payload = {
                "updated_at": _now_iso(),
                "papers": {pid: p.to_dict() for pid, p in self.papers.items()},
                "node_last_scout": self.node_last_scout,
                "query_last_scout": self.query_last_scout,
            }
            atomic_write_text_safe(
                self.cache_path,
                json.dumps(payload, indent=2, ensure_ascii=False),
            )

    def _http_get_text(self, url: str) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=self.request_timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _fetch_openalex(self, query: str, limit: int = 6) -> list[ScoutedPaper]:
        params = {
            "search": query,
            "per-page": str(max(1, min(20, limit))),
            "select": "id,title,publication_year,doi,cited_by_count,authorships,primary_location,best_oa_location,abstract_inverted_index",
        }
        api_key = (os.environ.get("OPENALEX_API_KEY") or "").strip()
        if api_key:
            params["api_key"] = api_key
        url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
        data = json.loads(self._http_get_text(url))
        results: list[ScoutedPaper] = []
        for w in data.get("results") or []:
            if not isinstance(w, dict):
                continue
            title = _clean_text(str(w.get("title") or ""))
            if not title:
                continue
            doi = str(w.get("doi") or "").strip()
            oa_id = str(w.get("id") or "").strip()
            best_oa = w.get("best_oa_location") or {}
            prim = w.get("primary_location") or {}
            landing = (
                (best_oa.get("landing_page_url") if isinstance(best_oa, dict) else "")
                or (prim.get("landing_page_url") if isinstance(prim, dict) else "")
                or doi
                or oa_id
            )
            src = prim.get("source") if isinstance(prim, dict) else {}
            venue = str(src.get("display_name") or "") if isinstance(src, dict) else ""
            authors: list[str] = []
            for a in (w.get("authorships") or [])[:5]:
                if isinstance(a, dict):
                    ad = a.get("author") or {}
                    if isinstance(ad, dict) and ad.get("display_name"):
                        authors.append(str(ad["display_name"]))
            abstract = _reconstruct_openalex_abstract(w.get("abstract_inverted_index"))
            pid_src = doi or oa_id or title
            pid = "OA_" + hashlib.sha1(pid_src.encode("utf-8")).hexdigest()[:12]
            results.append(
                ScoutedPaper(
                    paper_id=pid,
                    title=title,
                    authors=authors,
                    year=w.get("publication_year"),
                    source="openalex",
                    venue=venue,
                    doi=doi,
                    url=str(landing or ""),
                    cited_by_count=int(w.get("cited_by_count") or 0),
                    abstract=abstract[:2000],
                    queries_matched=[query],
                )
            )
        return results

    def _fetch_crossref(self, query: str, limit: int = 5) -> list[ScoutedPaper]:
        params = {
            "query": query,
            "rows": str(max(1, min(15, limit))),
            "select": "DOI,title,author,published-print,published-online,container-title,is-referenced-by-count,abstract,URL",
        }
        url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
        data = json.loads(self._http_get_text(url))
        items = (data.get("message") or {}).get("items") or []
        results: list[ScoutedPaper] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            titles = it.get("title") or []
            title = _clean_text(str(titles[0] if isinstance(titles, list) and titles else titles or ""))
            if not title:
                continue
            doi = str(it.get("DOI") or "").strip()
            doi_url = f"https://doi.org/{doi}" if doi else str(it.get("URL") or "")
            authors: list[str] = []
            for a in (it.get("author") or [])[:5]:
                if isinstance(a, dict):
                    full = f"{a.get('given', '')} {a.get('family', '')}".strip()
                    if full:
                        authors.append(full)
            year: int | None = None
            for yk in ("published-print", "published-online"):
                parts = (it.get(yk) or {}).get("date-parts") or []
                if parts and isinstance(parts[0], list) and parts[0]:
                    try:
                        year = int(parts[0][0])
                        break
                    except Exception:
                        pass
            venues = it.get("container-title") or []
            venue = str(venues[0] if isinstance(venues, list) and venues else "")
            abstract = _clean_text(str(it.get("abstract") or ""))
            pid_src = doi_url or title
            pid = "CR_" + hashlib.sha1(pid_src.encode("utf-8")).hexdigest()[:12]
            results.append(
                ScoutedPaper(
                    paper_id=pid,
                    title=title,
                    authors=authors,
                    year=year,
                    source="crossref",
                    venue=venue,
                    doi=doi_url if doi else "",
                    url=doi_url,
                    cited_by_count=int(it.get("is-referenced-by-count") or 0),
                    abstract=abstract[:2000],
                    queries_matched=[query],
                )
            )
        return results

    def _fetch_arxiv(self, query: str, limit: int = 4) -> list[ScoutedPaper]:
        now = time.time()
        until = self._provider_cooldowns.get("arxiv", 0.0)
        if now < until:
            raise RuntimeError(f"arxiv in cooldown ({int(until - now)}s remaining)")
        params = {
            "search_query": f"all:{query}",
            "start": "0",
            "max_results": str(max(1, min(10, limit))),
        }
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
        try:
            xml_text = self._http_get_text(url)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429, 503):
                self._provider_cooldowns["arxiv"] = now + self.arxiv_cooldown_s
            raise
        except Exception:
            self._provider_cooldowns["arxiv"] = now + min(300, self.arxiv_cooldown_s)
            raise

        root = ET.fromstring(xml_text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        results: list[ScoutedPaper] = []
        for entry in root.findall("atom:entry", ns):
            title = _clean_text(entry.findtext("atom:title", "", ns))
            if not title:
                continue
            summary = _clean_text(entry.findtext("atom:summary", "", ns))
            link = _clean_text(entry.findtext("atom:id", "", ns))
            pub = _clean_text(entry.findtext("atom:published", "", ns))
            year: int | None = int(pub[:4]) if len(pub) >= 4 and pub[:4].isdigit() else None
            authors = [
                _clean_text(a.findtext("atom:name", "", ns))
                for a in entry.findall("atom:author", ns)[:5]
            ]
            authors = [a for a in authors if a]
            pid = "AX_" + hashlib.sha1((link or title).encode("utf-8")).hexdigest()[:12]
            results.append(
                ScoutedPaper(
                    paper_id=pid,
                    title=title,
                    authors=authors,
                    year=year,
                    source="arxiv",
                    venue="arXiv",
                    url=link,
                    abstract=summary[:2000],
                    queries_matched=[query],
                )
            )
        return results

    @staticmethod
    def build_queries_for_node(node_id: str, title: str = "", lean_type: str = "") -> list[str]:
        nid = (node_id or "").upper()
        if "ORDERZERO" in nid:
            return [
                "Kolyvagin Euler system elliptic curves analytic rank zero Birch Swinnerton Dyer",
                "Gross Zagier Kolyvagin Heegner points Selmer group finiteness",
            ]
        if "ORDERONE" in nid:
            return [
                "Gross Zagier formula Heegner points elliptic curves rank one BSD",
                "Kolyvagin Euler system rank one Birch Swinnerton Dyer",
            ]
        if "HIGHERRANK" in nid or "PARITY" in nid:
            return [
                "Birch Swinnerton Dyer conjecture higher rank p-adic L-function Iwasawa Selmer",
                "Dokchitser parity conjecture Selmer rank Gross Zagier Kolyvagin higher rank",
            ]
        if "HASSE_WEIL" in nid:
            return [
                "modularity elliptic curves Hasse Weil L function analytic continuation",
                "Wiles Taylor modularity elliptic curves over Q analytic continuation",
            ]
        if "MORDELL_WEIL" in nid or "FINITE" in (lean_type or "").upper():
            return [
                "Mordell Weil theorem elliptic curves weak Mordell Weil descent",
                "canonical height elliptic curves torsion points finite generation",
            ]
        kws = sorted(_tokenize_kw(f"{title} {lean_type}"))[:6]
        if kws:
            return [
                "Birch Swinnerton Dyer elliptic curve " + " ".join(kws[:4]),
                "elliptic curve L-function Selmer rank GRH",
            ]
        return ["Birch Swinnerton Dyer conjecture elliptic curve L-function"]

    def _merge_papers(self, incoming: list[ScoutedPaper], *, node_id: str) -> int:
        if not incoming:
            return 0
        with self._lock:
            self.reload()
            by_doi: dict[str, str] = {}
            by_norm: dict[str, str] = {}
            for pid, p in self.papers.items():
                if p.doi:
                    by_doi[p.doi.lower()] = pid
                nt = _norm_title(p.title)
                if nt:
                    by_norm[nt] = pid

            added = 0
            for cand in incoming:
                nt = _norm_title(cand.title)
                doi_key = cand.doi.lower().strip()
                existing_pid = (
                    by_doi.get(doi_key) if doi_key else None
                ) or by_norm.get(nt)
                if existing_pid and existing_pid in self.papers:
                    cur = self.papers[existing_pid]
                    if node_id and node_id not in cur.node_ids:
                        cur.node_ids.append(node_id)
                    for q in cand.queries_matched:
                        if q and q not in cur.queries_matched:
                            cur.queries_matched.append(q)
                    if len(cand.abstract) > len(cur.abstract):
                        cur.abstract = cand.abstract
                    if cand.cited_by_count > cur.cited_by_count:
                        cur.cited_by_count = cand.cited_by_count
                    if not cur.url and cand.url:
                        cur.url = cand.url
                    continue

                if node_id and node_id not in cand.node_ids:
                    cand.node_ids.append(node_id)
                self.papers[cand.paper_id] = cand
                if doi_key:
                    by_doi[doi_key] = cand.paper_id
                if nt:
                    by_norm[nt] = cand.paper_id
                added += 1

            self.save()
            return added

    def _run_providers(self, queries: list[str], *, max_papers: int) -> tuple[list[ScoutedPaper], dict[str, str]]:
        collected: list[ScoutedPaper] = []
        errors: dict[str, str] = {}
        per_q = max(3, min(6, max_papers))
        for q in queries[:2]:
            for pname, fn in (
                ("openalex", self._fetch_openalex),
                ("crossref", self._fetch_crossref),
                ("arxiv", self._fetch_arxiv),
            ):
                try:
                    collected.extend(fn(q, limit=per_q))
                except Exception as exc:  # noqa: BLE001
                    errors[f"{pname}:{q[:32]}"] = str(exc)[:180]
        return collected, errors

    def scout_for_node(
        self,
        node_id: str,
        title: str = "",
        lean_type: str = "",
        *,
        max_papers: int = 6,
        ttl_seconds: int = 21600,
        force: bool = False,
    ) -> dict[str, Any]:
        """Fetch/refresh relevant external papers for a BSD DAG node (TTL cached)."""
        now = time.time()
        with self._lock:
            self.reload()
            last_ts = float(self.node_last_scout.get(node_id, 0.0) or 0.0)
            if not force and last_ts > 0 and (now - last_ts) < ttl_seconds:
                cached_list = self.list_papers(node_id=node_id, limit=max_papers)
                return {
                    "node_id": node_id,
                    "cached": True,
                    "newly_added": 0,
                    "total_cached": len(self.papers),
                    "papers": cached_list,
                    "provider_errors": {},
                }

        queries = self.build_queries_for_node(node_id, title, lean_type)
        collected, errors = self._run_providers(queries, max_papers=max_papers)
        newly_added = self._merge_papers(collected, node_id=node_id)
        with self._lock:
            self.node_last_scout[node_id] = time.time()
            self.save()
        return {
            "node_id": node_id,
            "cached": False,
            "newly_added": newly_added,
            "fetched_raw": len(collected),
            "total_cached": len(self.papers),
            "papers": self.list_papers(node_id=node_id, limit=max_papers),
            "provider_errors": errors,
        }

    def scout_query(
        self,
        query: str,
        *,
        node_id: str = "GLOBAL",
        max_papers: int = 6,
    ) -> dict[str, Any]:
        """Execute an explicit literature search query and cache results."""
        clean_q = (query or "").strip()
        if not clean_q:
            return {"query": "", "newly_added": 0, "total_cached": len(self.papers), "papers": [], "provider_errors": {}}
        collected, errors = self._run_providers([clean_q], max_papers=max_papers)
        newly_added = self._merge_papers(collected, node_id=node_id)
        with self._lock:
            self.query_last_scout[clean_q] = time.time()
            self.save()
        return {
            "query": clean_q,
            "node_id": node_id,
            "newly_added": newly_added,
            "fetched_raw": len(collected),
            "total_cached": len(self.papers),
            "papers": self.list_papers(query=clean_q, limit=max_papers),
            "provider_errors": errors,
        }

    def list_papers(
        self,
        *,
        node_id: str = "",
        query: str = "",
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        with self._lock:
            self.reload()
            papers = list(self.papers.values())

        q_tokens = _tokenize_kw(query)
        scored: list[tuple[float, ScoutedPaper]] = []
        for p in papers:
            score = 0.0
            if node_id and node_id in p.node_ids:
                score += 100.0
            if p.abstract:
                score += 20.0
            score += min(15.0, float(p.cited_by_count) / 10.0)
            if q_tokens:
                hay = f"{p.title} {p.abstract} {' '.join(p.queries_matched)}".lower()
                overlap = sum(1 for tok in q_tokens if tok in hay)
                if overlap == 0 and not (node_id and node_id in p.node_ids):
                    continue
                score += overlap * 18.0
            elif node_id and node_id not in p.node_ids:
                continue
            scored.append((score, p))

        scored.sort(key=lambda pair: (-pair[0], -(pair[1].year or 0), pair[1].title))
        return [p.to_dict() for _sc, p in scored[: max(1, limit)]]

    def build_prompt_context(
        self,
        node_id: str,
        title: str = "",
        lean_type: str = "",
        *,
        limit: int = 5,
    ) -> str:
        """Format cached relevant literature for R:HYPOTHESIS_SYNTHESIZER & R:MATHEMATICIAN."""
        with self._lock:
            self.reload()
            papers = list(self.papers.values())
        if not papers:
            return ""
        q_tokens = _tokenize_kw(f"{title} {lean_type} birch swinnerton dyer elliptic rank selmer")
        scored: list[tuple[float, ScoutedPaper]] = []
        for p in papers:
            sc = 0.0
            if node_id and node_id in p.node_ids:
                sc += 60.0
            if p.abstract:
                sc += 20.0
            hay = f"{p.title} {p.abstract}".lower()
            sc += 8.0 * sum(1 for tok in q_tokens if tok in hay)
            sc += min(10.0, float(p.cited_by_count) / 25.0)
            scored.append((sc, p))
        scored.sort(key=lambda pair: (-pair[0], -(pair[1].year or 0)))

        top = [p for sc, p in scored[: max(1, limit)] if sc > 0]
        if not top:
            return ""
        lines = ["=== LIVE EXTERNAL LITERATURE SCOUT (OpenAlex / Crossref / arXiv — IDEA SOURCE ONLY) ==="]
        for idx, p in enumerate(top, start=1):
            auth = ", ".join(p.authors[:3]) or "Unknown"
            yr = str(p.year or "n.d.")
            ref = p.url or p.doi or p.source
            abs_snip = (p.abstract or "").strip()[:320]
            lines.append(
                f"{idx}. [{p.paper_id}] **{p.title}** ({auth}, {yr}; citations={p.cited_by_count}, {p.source}) — {ref}"
            )
            if abs_snip:
                lines.append(f"   Abstract: {abs_snip}")
        return "\n".join(lines)
