"""src/reinmann/experiments/bsd_benchmark.py — deterministic journal benchmarks for the BSD engine.

Reads `reports/bsd_dag/research_journal.jsonl` (one attempt record per line) and
produces reproducible success/failure KPIs without any LLM or Lean calls:

  * outcome classes (accepted, lean_compile_error, forbidden_escape, no_lean_block,
    refused, other, non_mathematical)
  * attempt concentration per DAG node (finding nodes that eat the budget)
  * acceptance rate and attempts-per-acceptance over a window

This is the measurement layer used by the roadmap (Faz 0 / Faz 8); it must stay
pure and deterministic so CI and audits can rely on it.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "OUTCOME_CLASSES",
    "classify_attempt",
    "summarize_attempts",
    "load_journal",
]

# Outcome classes mirror the roadmap's failure taxonomy.
OUTCOME_CLASSES: tuple[str, ...] = (
    "accepted",
    "lean_compile_error",
    "forbidden_escape",
    "no_lean_block",
    "refused",
    "non_mathematical",
    "other",
)

_NON_MATHEMATICAL_CODES = {
    "PROVIDER_ERROR",
    "NETWORK_ERROR",
    "MODEL_EXCEPTION",
    "TIMEOUT",
    "ENVIRONMENT_ERROR",
}


def _last_turn(record: dict[str, Any]) -> dict[str, Any]:
    turns = record.get("turn_history") or []
    return turns[-1] if turns and isinstance(turns[-1], dict) else {}


def _field(record: dict[str, Any], key: str) -> str:
    value = record.get(key)
    if value in (None, ""):
        value = _last_turn(record).get(key)
    return str(value or "")


def classify_attempt(record: dict[str, Any]) -> str:
    """Maps one journal record to exactly one outcome class (order matters)."""
    if record.get("accepted"):
        return "accepted"
    code = _field(record, "rejection_code").upper()
    stage = _field(record, "stage").upper()
    if code in _NON_MATHEMATICAL_CODES or "TIMEOUT" in code:
        return "non_mathematical"
    if code == "MODEL_REFUSED":
        return "refused"
    if "GATE2_FORBIDDEN_ESCAPE_HATCH" in code:
        return "forbidden_escape"
    if code == "NO_LEAN_BLOCK":
        return "no_lean_block"
    if code == "LEAN_COMPILE_ERROR" or "LAKE_BUILD" in stage:
        return "lean_compile_error"
    return "other"


def summarize_attempts(
    records: Iterable[dict[str, Any]],
    *,
    window: int | None = None,
) -> dict[str, Any]:
    """Aggregates journal records into benchmark KPIs.

    `window` restricts the analysis to the last N records (roadmap audits use 100).
    """
    rows = list(records)
    total = len(rows)
    selected = rows[-window:] if window else rows
    counts = Counter(classify_attempt(r) for r in selected)
    by_class = {name: counts.get(name, 0) for name in OUTCOME_CLASSES}

    per_node = Counter(str(r.get("node_id") or "") for r in selected)
    top_nodes = per_node.most_common(5)
    top2 = sum(c for _n, c in per_node.most_common(2))
    accepted = by_class["accepted"]
    n = len(selected)
    return {
        "journal_total": total,
        "window": window if window else total,
        "analyzed": n,
        "outcomes": by_class,
        "acceptance_rate": (accepted / n) if n else 0.0,
        "attempts_per_acceptance": (n / accepted) if accepted else None,
        "top_nodes": [{"node_id": node, "attempts": c} for node, c in top_nodes],
        "top2_node_attempt_share": (top2 / n) if n else 0.0,
    }


def load_journal(path: str | Path) -> list[dict[str, Any]]:
    """Loads a JSONL research journal; blank lines are ignored."""
    records: list[dict[str, Any]] = []
    text = Path(path).read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(json.loads(line))
    return records
