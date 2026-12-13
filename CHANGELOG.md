# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
date-based tags (`baseline/*`) while the research system matures.

## [Unreleased]

### Added
- Deterministic journal benchmark (`reinmann.experiments.bsd_benchmark`,
  `scripts/benchmark_bsd_journal.py`) with roadmap baseline at
  `reports/roadmap/baseline_20261213.json`.
- Gate 4 canonical statement comparison: ASCII/Unicode respelling (`->` vs `→`,
  `forall` vs `∀`) no longer evades restatement or duplicate-subgoal checks.
- OSS scaffolding: CI workflow, issue/PR templates, security policy, code of
  conduct, contributing guide.

## 2026-12-13

### Added
- Weak BSD Phase 2: Lean compile-error diagnosis (first-error normalization,
  fingerprints) and targeted repair feedback in the explorer loop.
- Weak BSD Phase 1: weak-scope target selector, shared-leaf accounting and
  repeat-failure limits in the Proof-DAG scheduler.

## 2026-12-03

### Added
- Sound acceptance oracle (`bsd_verify` gates V1–V5, fail-closed) with
  adversarial red/accept fixture suites and a legacy mutation control.
- Read-only corpus audit script (modules, closed/reduced nodes, reachability).

### Fixed
- Axiom-audit import deduplication; `Nat`-shadow type-lock fixture compilation.
- Transient OneDrive `.olean` read retries; Lean concurrency capped at 2.

## 2026-12-01 — initial public baseline

### Added
- BSD Proof-DAG engine, explorer, kernel submission wall and experiment
  journals (snapshot before the sound-acceptance-oracle work).
