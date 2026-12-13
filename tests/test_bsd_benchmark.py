"""tests/test_bsd_benchmark.py — deterministic journal benchmark tests."""
from __future__ import annotations

from reinmann.experiments.bsd_benchmark import (
    OUTCOME_CLASSES,
    classify_attempt,
    load_journal,
    summarize_attempts,
)


def _rec(node="N1", **kw):
    base = {"node_id": node, "accepted": False}
    base.update(kw)
    return base


def test_classification_matches_journal_codes():
    assert classify_attempt(_rec(accepted=True)) == "accepted"
    assert classify_attempt(_rec(stage="GATE_3_LAKE_BUILD", rejection_code="LEAN_COMPILE_ERROR")) == "lean_compile_error"
    assert classify_attempt(_rec(rejection_code="GATE2_FORBIDDEN_ESCAPE_HATCH")) == "forbidden_escape"
    assert classify_attempt(_rec(rejection_code="NO_LEAN_BLOCK")) == "no_lean_block"
    assert classify_attempt(_rec(stage="MODEL_REFUSED", rejection_code="MODEL_REFUSED")) == "refused"
    assert classify_attempt(_rec(rejection_code="PROVIDER_ERROR")) == "non_mathematical"
    assert classify_attempt(_rec(rejection_code="MISSING_SUBGOALS_JSON")) == "other"


def test_classification_falls_back_to_last_turn():
    rec = _rec(turn_history=[{"stage": "GATE_3_LAKE_BUILD", "rejection_code": "LEAN_COMPILE_ERROR"}])
    assert classify_attempt(rec) == "lean_compile_error"


def test_summarize_window_and_concentration():
    rows = []
    for _ in range(61):
        rows.append(_rec("HOT_A", rejection_code="LEAN_COMPILE_ERROR"))
    for _ in range(17):
        rows.append(_rec("HOT_B", rejection_code="GATE2_FORBIDDEN_ESCAPE_HATCH"))
    for _ in range(9):
        rows.append(_rec("N2", rejection_code="NO_LEAN_BLOCK"))
    for _ in range(3):
        rows.append(_rec("N3", rejection_code="MODEL_REFUSED"))
    for _ in range(6):
        rows.append(_rec("N4", rejection_code="MISSING_SUBGOALS_JSON"))
    for _ in range(4):
        rows.append(_rec("N5", accepted=True))

    report = summarize_attempts(rows)
    assert report["analyzed"] == 100
    assert report["outcomes"] == {
        "accepted": 4,
        "lean_compile_error": 61,
        "forbidden_escape": 17,
        "no_lean_block": 9,
        "refused": 3,
        "non_mathematical": 0,
        "other": 6,
    }
    assert report["acceptance_rate"] == 0.04
    assert report["attempts_per_acceptance"] == 25.0
    assert report["top_nodes"][0] == {"node_id": "HOT_A", "attempts": 61}
    assert report["top2_node_attempt_share"] == 0.78


def test_window_uses_last_n_records(tmp_path):
    p = tmp_path / "j.jsonl"
    p.write_text('{"node_id": "OLD", "accepted": true}\n\n{"node_id": "NEW", "rejection_code": "NO_LEAN_BLOCK"}\n', encoding="utf-8")
    rows = load_journal(p)
    assert len(rows) == 2
    report = summarize_attempts(rows, window=1)
    assert report["journal_total"] == 2
    assert report["analyzed"] == 1
    assert report["outcomes"]["no_lean_block"] == 1
    assert report["outcomes"]["accepted"] == 0
    assert set(report["outcomes"]) == set(OUTCOME_CLASSES)


def test_empty_journal_is_safe():
    report = summarize_attempts([], window=100)
    assert report["analyzed"] == 0
    assert report["acceptance_rate"] == 0.0
    assert report["attempts_per_acceptance"] is None
    assert report["top2_node_attempt_share"] == 0.0
