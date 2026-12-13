# İdrak AMS — Agentic Math System

**AMS** is an autonomous, kernel-verified mathematical research engine. It runs a
multi-agent LLM pipeline over a **Proof-DAG** and forces every produced Lean 4
proof through a real **Lean kernel wall** before it is allowed to affect the
search state. The system is built around a "zero-escape" architecture: no proof
counts unless the kernel accepts it, and no target counts unless it matches a
SHA-256-pinned formal statement.

The active research corpus targets the **weak Birch–Swinnerton-Dyer conjecture**
(equality of the Mordell–Weil rank and the order of vanishing of the
L-function at `s = 1`) for elliptic curves over `ℚ`, formalized in
Lean 4 (`v4.33.1`) + Mathlib. Earlier experiments on computational complexity
(`P vs NP` spine) remain in the codebase as corpus tooling.

> **Status honesty:** no end-to-end theorem has been proved. The pinned target
> `Statement.WeakBSDAll` in `proofs/bsd_v1_lean/Statement.lean` is still open.
> Reports measure progress (nodes reduced, kernel-checked lemmas, failure
> taxonomy), not theorem closure.

## How it works

- **Proof-DAG scheduler** (`src/reinmann/experiments/bsd_proof_dag.py`) picks the
  next open obligation for each worker, honouring Weak-BSD scope, shared leaves,
  reduction structure and repeat-failure limits.
- **Explorer loop** (`src/reinmann/experiments/bsd_explorer.py`) drives worker
  prompts, records attempts, normalizes the first Lean error into a fingerprint
  and feeds targeted diagnosis back into repair prompts.
- **Kernel submission wall** (`src/reinmann/experiments/bsd_kernel_engine.py`,
  `bsd_verify.py`) re-verifies statement immutability, compiles submissions with
  Lake/Lean and rejects unanchored side lemmas, with anti-vacuity probes.
- **Dashboard** (`src/reinmann/web/bsd_dashboard.py`) exposes a read-only
  FastAPI panel over the live DAG and journals.

## Repository layout

```text
proofs/bsd_v1_lean/            # Lean 4 + Mathlib BSD corpus (pinned Statement.lean)
src/reinmann/experiments/      # scheduler, explorer, kernel wall, verifiers
src/reinmann/web/              # BSD research dashboard (FastAPI)
scripts/                       # runners, corpus audits, soak harnesses
spec/                          # event/metric/invariant contracts
tests/                         # pytest suites (unit + kernel adversarial fixtures)
docs/                          # system documentation (Turkish)
reports/                       # experiment journals, audits, DAG snapshots
```

## Quick start

Requirements: Python 3.11+, and for kernel-verification tests a Lean toolchain
(`elan` + `lake`) on `PATH`.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate

pip install -e ".[core,verify,complexity,llm-api,web,test]"

cp .env.example .env        # fill in provider keys locally; .env is gitignored

pytest tests/ -q
```

Suite anatomy (measured 2026-12-13, without a Lean toolchain):

| Suite | Result | Notes |
| --- | --- | --- |
| `tests/test_bsd_system.py` | 91 passed | mocked kernel |
| `tests/test_bsd_verify_adversarial.py` | 37 cases auto-skipped | requires `lake` (Lean 4.33.1 + Mathlib) |

### Building the Lean corpus

```bash
cd proofs/bsd_v1_lean
lake build Statement BSD
```

## Configuration and secrets

All provider credentials are read from environment variables. `.env` is
gitignored; only `.env.example` is tracked. See [SECURITY.md](SECURITY.md) for
the disclosure process.

## Documentation

- [docs/BSD_MOTORU_TEKNIK_DOKUMAN.md](docs/BSD_MOTORU_TEKNIK_DOKUMAN.md) — full
  system document (Turkish).
- [spec/](spec/) — machine-readable contracts (events, invariants, statuses).
- [CHANGELOG.md](CHANGELOG.md) — release history.

## Contributing

Bug reports, lemma corpus improvements and scheduler tests are welcome. Read
[CONTRIBUTING.md](CONTRIBUTING.md) first. Please do not open PRs that weaken the
pinned target, relax the kernel wall, or add `sorry`/non-standard axioms.

## License

[MIT](LICENSE) © 2026 MED-Zenith
