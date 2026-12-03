"""
src/reinmann/experiments/bsd_blueprint.py — Persistent 3-Track BSD Blueprint & Bottom-Up Ladder.

Organizes the autonomous BSD research pipeline into three verified, non-wandering tracks:
  - Track 1 (Lean 4 Infrastructure & Bottom-Up Micro-Ladder): audits open-source Lean 4 assets
    (`Mathlib.NumberTheory.Height` v4.33.1, `MichaelStollBayreuth/EllipticCurves` v4.37.0-rc1,
    and local `lean-grh` v4.35.0) and prioritizes immediately closable pure analysis/algebra leaves.
  - Track 2 (Rank >= 2 Pre-Lean Discovery & Falsification): locks synthesis onto 3 deep attack
    tracks backed by real Cremona/LMFDB benchmark curves (rank 0, 1, 2, 3, 4) and skeptic culling.
  - Track 3 (Continuous State): syncs `blueprint.json` and `BSD_BLUEPRINT.md` on startup and waves.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from reinmann.experiments.bsd_ec_benchmark import BENCHMARK_CURVES
from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
from reinmann.experiments.bsd_proof_dag import (
    BSDProofDAG,
    _is_classical_known_node,
    _is_micro_closable_node,
)
from reinmann.verify.process_guard import atomic_write_text_safe

__all__ = [
    "BLUEPRINT_TRACKS",
    "INFRASTRUCTURE_AUDIT",
    "classify_track",
    "BSDBlueprint",
]


BLUEPRINT_TRACKS: dict[str, dict[str, Any]] = {
    "TRACK_A_KUDLA_RALLIS_HGZ": {
        "title": "Track A — Kudla–Rallis Iterated Theta/Seesaw × Higher Gross–Zagier",
        "goal": "Bridge central Taylor jet order q >= 2 to Néron–Tate Gram regulator and independent points.",
        "keywords": ("rallis", "seesaw", "theta", "gross", "zagier", "kudla", "gram", "regulator", "jet", "height"),
    },
    "TRACK_B_PARITY_TWIST_INDUCTION": {
        "title": "Track B — Dokchitser Parity × Quadratic Twist (ZeroFreeTwist) Rank-Drop Induction",
        "goal": "Induct analytic/algebraic rank comparisons via effective Chebotarev twist families and explicit formulas.",
        "keywords": ("parity", "dokchitser", "twist", "chebotarev", "mestre", "explicit", "repulsion", "frobenius"),
    },
    "TRACK_C_GARRETT_NEKOVAR_SELMER": {
        "title": "Track C — Garrett Triple-Product p-adic L × Nekovář Selmer Complexes",
        "goal": "Bound p-Selmer corank and extract Mordell–Weil lattice embeddings via derived Euler classes.",
        "keywords": ("selmer", "nekovar", "nekovář", "garrett", "stark", "iwasawa", "kisin", "chabauty", "kummer", "kolyvagin", "euler", "bhargava"),
    },
}


INFRASTRUCTURE_AUDIT: list[dict[str, Any]] = [
    {
        "asset": "Mathlib.NumberTheory.Height (local Lean 4.33.1)",
        "status": "READY_IMPORT",
        "declarations": 150,
        "notes": "Directly importable in bsd_v1_lean (Basic: 85, NumberField: 30, MvPolynomial: 25, Projectivization: 9, EllipticCurve: 1).",
    },
    {
        "asset": "MichaelStollBayreuth/EllipticCurves (Lean 4.37.0-rc1)",
        "status": "PORT_CANDIDATE",
        "declarations": None,
        "notes": "Complete sorry-free Mordell–Weil theorem, explicit 2-descent, 2-Selmer group, and local formal group; requires porting from v4.37.0-rc1 to v4.33.1.",
    },
    {
        "asset": "Local lean-grh corpus (RH.GRH + RH.Compact, Lean 4.35.0)",
        "status": "PORT_CANDIDATE",
        "declarations": 31244,
        "notes": "Indexed locally (RH.GRH: 22131, RH.Compact: 9113) with Kisin, SelmerData, SiegelWeil.RallisInner, Weil.Seesaw, QuadraticTwist, Minkowski.",
    },
]


def classify_track(title: str, sources: list[str], mechanism: str) -> str:
    """Deterministically assigns an idea to one of the 3 locked rank >= 2 discovery tracks."""
    blob = " ".join([title or "", " ".join(sources or []), mechanism or ""]).lower()
    best_id = "TRACK_A_KUDLA_RALLIS_HGZ"
    best_score = -1
    for tid, spec in BLUEPRINT_TRACKS.items():
        score = sum(blob.count(kw) for kw in spec["keywords"])
        if score > best_score:
            best_score = score
            best_id = tid
    return best_id


class BSDBlueprint:
    """Thread-safe persistent coordinator for the 3-Track BSD Blueprint."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.exists():
                return {}
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                return raw if isinstance(raw, dict) else {}
            except Exception:
                return {}

    def sync(self, idea_lab: BSDIdeaLab, dag: BSDProofDAG) -> dict[str, Any]:
        """Rebuilds `blueprint.json` and `BSD_BLUEPRINT.md` from live Idea Lab and Proof DAG state."""
        with self._lock:
            idea_lab.reload()
            dag.reload()

            micro_ladder: list[dict[str, Any]] = []
            open_higher_rank: list[dict[str, Any]] = []
            classical_paused = 0
            for n in dag.nodes.values():
                if _is_micro_closable_node(n):
                    micro_ladder.append(
                        {
                            "node_id": n.node_id,
                            "title": n.title,
                            "status": n.status,
                            "depth": n.depth,
                            "attempts": n.attempts,
                            "failed_attempts": n.failed_attempts,
                        }
                    )
                if n.status == "OPEN":
                    if _is_classical_known_node(n):
                        classical_paused += 1
                    elif n.node_id != "ROOT_STRONG_BSD":
                        open_higher_rank.append(
                            {
                                "node_id": n.node_id,
                                "title": n.title,
                                "depth": n.depth,
                                "attempts": n.attempts,
                                "micro_closable": _is_micro_closable_node(n),
                            }
                        )

            micro_ladder.sort(key=lambda x: (0 if x["status"] == "OPEN" else 1, x["attempts"], x["node_id"]))
            open_higher_rank.sort(key=lambda x: (0 if x["micro_closable"] else 1, x["attempts"], x["depth"]))

            tracks_out: dict[str, dict[str, Any]] = {}
            for tid, spec in BLUEPRINT_TRACKS.items():
                tracks_out[tid] = {
                    "track_id": tid,
                    "title": spec["title"],
                    "goal": spec["goal"],
                    "active_ideas": [],
                    "proved_count": 0,
                    "promising_count": 0,
                    "refuted_count": 0,
                }

            for idea in sorted(idea_lab.ideas.values(), key=lambda i: (i.score, i.updated_at), reverse=True):
                tid = classify_track(idea.title, idea.sources, idea.bridge_mechanism)
                bucket = tracks_out[tid]
                is_refuted = idea.status == "REFUTED" or idea.skeptic_verdict == "REFUTED"
                if is_refuted:
                    bucket["refuted_count"] += 1
                    continue
                if idea.status == "PROVED":
                    bucket["proved_count"] += 1
                if idea.skeptic_verdict == "PROMISING":
                    bucket["promising_count"] += 1
                if idea.status in ("PROVED", "PINNED", "TESTED", "PROPOSED") or idea.python_passed is True:
                    bucket["active_ideas"].append(
                        {
                            "idea_id": idea.idea_id,
                            "node_id": idea.node_id,
                            "title": idea.title,
                            "status": idea.status,
                            "skeptic_verdict": idea.skeptic_verdict,
                            "python_passed": idea.python_passed,
                            "score": idea.score,
                            "domains": len(idea.sources),
                        }
                    )

            curves_summary = [
                {
                    "label": c.label,
                    "conductor": c.conductor,
                    "rank": c.rank,
                    "analytic_order": c.analytic_order,
                }
                for c in BENCHMARK_CURVES.values()
            ]

            payload: dict[str, Any] = {
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "dag_counts": dag.counts(),
                "classical_paused_count": classical_paused,
                "open_higher_rank_count": len(open_higher_rank),
                "micro_ladder": micro_ladder,
                "open_higher_rank": open_higher_rank,
                "tracks": tracks_out,
                "infrastructure_audit": INFRASTRUCTURE_AUDIT,
                "benchmark_curves": curves_summary,
            }
            atomic_write_text_safe(self.path, json.dumps(payload, ensure_ascii=False, indent=2))
            self._write_markdown(payload)
            return payload

    def _write_markdown(self, payload: dict[str, Any]) -> None:
        lines = [
            "# İDRAK BSD — 3 Hatlı Blueprint ve Mikro-Merdiven Yol Haritası",
            "",
            f"- **Son Güncelleme:** `{payload['updated_at']}`",
            f"- **DAG:** `{payload['dag_counts']}` | **Beklemedeki Klasik Düğüm:** `{payload['classical_paused_count']}` | **Aktif Rank ≥ 2 / Çekirdek Düğüm:** `{payload['open_higher_rank_count']}`",
            "",
            "## Hat 1 — Hazır Lean 4 Altyapı Denetimi",
        ]
        for item in payload["infrastructure_audit"]:
            decls = f" ({item['declarations']} bildirim)" if item.get("declarations") else ""
            lines.append(f"- **[{item['status']}] {item['asset']}{decls}:** {item['notes']}")

        lines.extend(["", "## Hat 1C — Aşağıdan-Yukarıya (Bottom-Up) Kapanabilir Mikro-Merdiven"])
        for row in payload["micro_ladder"]:
            lines.append(
                f"- `{row['status']}` `{row['node_id']}` (deneme={row['attempts']}): {row['title']}"
            )

        lines.extend(["", "## Hat 2 — Kilitli 3 Keşif & Çürütme Hattı (Rank ≥ 2)"])
        for tid, t in payload["tracks"].items():
            lines.append(f"### {t['title']}")
            lines.append(
                f"- **Hedef:** {t['goal']}\n"
                f"- **Sayaç:** `{len(t['active_ideas'])}` aktif aday · `{t['promising_count']}` PROMISING · `{t['proved_count']}` PROVED · `{t['refuted_count']}` mezarlık (REFUTED)"
            )
            for idea in t["active_ideas"][:5]:
                py_s = "PASS" if idea["python_passed"] is True else "-"
                lines.append(
                    f"  - `[{idea['idea_id']}]` **{idea['title']}** (skor={idea['score']}, skeptic={idea['skeptic_verdict']}, python={py_s}, alan={idea['domains']})"
                )
            lines.append("")

        lines.append("## Sayısal Doğrulama Eğri Havuzu (Rank 0–4)")
        lines.append(
            "- "
            + ", ".join(
                f"`{c['label']}` (N={c['conductor']}, rank={c['rank']})"
                for c in payload["benchmark_curves"]
            )
        )
        atomic_write_text_safe(self.path.with_name("BSD_BLUEPRINT.md"), "\n".join(lines))
