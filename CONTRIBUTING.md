# Contributing to İdrak AMS

Thanks for your interest. This project is a research engine; the most valuable
contributions are precise bug reports, scheduler/verifier tests, and corpus
improvements that survive the kernel wall.

## Ground rules

- Never weaken the pinned formal target (`proofs/bsd_v1_lean/Statement.lean`),
  its SHA-256 lock, or the kernel submission wall.
- No `sorry`, no non-standard axioms, no unanchored side lemmas in accepted
  artifacts.
- Keep changes scoped: one logical change per pull request.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[core,verify,complexity,llm-api,web,test,dev]"
cp .env.example .env             # local only; never commit credentials
```

## Tests

```bash
pytest tests/ -q
```

- `tests/test_bsd_system.py` runs without Lean (mocked kernel).
- `tests/test_bsd_verify_adversarial.py` compiles fixtures with Lake and
  auto-skips when `lake` is not on `PATH`. Install `elan`/Lean 4.33.1 to run it:
  `curl -sSf https://elan.lean-lang.org/elan-init.sh | sh`.

Run `ruff check src tests` and `pytest tests/ -q` before opening a PR.

## Pull requests

1. Fork the repository and create a topic branch.
2. Include a test that fails before the fix and passes after it.
3. In the PR description, state what changed, why, and how it was verified.
   Separate mocked results from real Lean runs.
4. Do not claim research progress that the kernel has not produced.

## Reports and journals

`reports/` contains experiment journals. If a change alters a journal format,
update the related files in `spec/` in the same PR.
