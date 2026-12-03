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


def _count_lean_errors(diagnostics: str) -> int:
    if not diagnostics or not diagnostics.strip():
        return 0
    cnt = len(re.findall(r":\s*error(?:\([^)]*\))?:", diagnostics))
    return cnt if cnt > 0 else 1


def _slug_id(text: str, max_len: int = 18) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")
    return (cleaned[:max_len] or "SUB").upper()


def _norm_lean_type(expr: str) -> str:
    return re.sub(r"\s+", " ", (expr or "").strip())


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

    def acquire_open_nodes(
        self,
        count: int = 1,
        *,
        weak_bsd_only: bool = True,
        higher_rank_focus: bool = False,
        classical_only: bool = False,
    ) -> list[BsdNode]:
        """Selects OPEN nodes cleanly with NO permanent deadlock and balanced frontier rotation:
        1. Reloads disk state under cross-process lock so live Web UI / peer worker edits take effect
        2. Pinned nodes first
        3. When `weak_bsd_only=True` (default), filters out `ROOT_STRONG_BSD` unless explicitly pinned
           or no other OPEN node exists (focuses 100% of capacity on sorry-free Weak BSD)
        4. When `classical_only=True`, restricts strictly to 1922-2001 classical infrastructure nodes
           (never spills into rank >= 2 nodes).
        5. When `higher_rank_focus=True`, skips 1922-2001 known classical infrastructure nodes
           (Mordell-Weil, Modularity/Hasse-Weil, Order-0/1) unless pinned so 100% of effort goes to rank >= 2
        6. Round-robin by fewest `attempts`, prioritizing nodes with a near-compiling `best_partial_draft`
           and shallower fronts (`n.depth`) so all active branches advance fairly without single-branch starvation."""
        with self._lock:
            with self._dag_lock():
                self.reload()
            opens = [n for n in self.nodes.values() if n.status == "OPEN"]
            if not opens:
                return []
            if classical_only:
                opens = [n for n in opens if _is_classical_known_node(n)]
                if not opens:
                    return []
                opens.sort(
                    key=lambda n: (
                        0 if n.pinned else 1,
                        0 if (_is_micro_closable_node(n) and n.failed_attempts < 3) else 1,
                        n.attempts,
                        0
                        if (
                            isinstance(n.best_partial_draft, dict)
                            and int(n.best_partial_draft.get("error_count", 99) or 99) <= 3
                        )
                        else 1,
                        n.depth,
                        n.created_at,
                    )
                )
                return [BsdNode.from_dict(n.to_dict()) for n in opens[: max(1, int(count))]]
            if weak_bsd_only:
                non_strong = [n for n in opens if n.node_id != "ROOT_STRONG_BSD" or n.pinned]
                if non_strong:
                    opens = non_strong
            if higher_rank_focus:
                non_classical = [
                    n for n in opens
                    if (not _is_classical_known_node(n)) or n.pinned
                ]
                if non_classical:
                    opens = non_classical
            mw = self.nodes.get("SEED_MORDELL_WEIL_FINITE")
            mw_open = mw is not None and mw.status != "CLOSED"
            at_leaf_cap = self.count_open_dynamic_leaves() >= MAX_OPEN_DYNAMIC_LEAVES

            def _sort_key(n: BsdNode) -> tuple[Any, ...]:
                # Keep sorryAx-blocked ROOT_STRONG_BSD at the back unless pinned or nothing else open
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
                if higher_rank_focus:
                    return (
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
                        0 if n.pinned else 1,
                        is_strong_blocked,
                        is_closable_algebra,
                        n.attempts,
                        has_good_draft,
                        -n.depth,
                        n.created_at,
                    )
                return (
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
            return [BsdNode.from_dict(n.to_dict()) for n in chosen]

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
