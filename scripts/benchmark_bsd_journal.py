"""scripts/benchmark_bsd_journal.py — reproducible KPIs from the BSD research journal.

Usage:
    python scripts/benchmark_bsd_journal.py [--journal PATH] [--window N] [--json-out PATH]

No network, no LLM, no Lean: safe to run in CI and audits.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reinmann.experiments.bsd_benchmark import load_journal, summarize_attempts  # noqa: E402

DEFAULT_JOURNAL = ROOT / "reports" / "bsd_dag" / "research_journal.jsonl"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(DEFAULT_JOURNAL))
    parser.add_argument("--window", type=int, default=100, help="analyze the last N records (0 = all)")
    parser.add_argument("--json-out", default="", help="optional path to write the report as JSON")
    args = parser.parse_args(argv)

    records = load_journal(args.journal)
    report = summarize_attempts(records, window=args.window or None)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
