import Statement

/-!
# BSD v1 — Challenge Targets

The open goals the AMS Proof-DAG engine must close. The `sorry`s below are the
*targets themselves* (mirroring `Challenge.lean` of the P vs NP project); every side
lemma promoted into `BSD/Verified/` must be `sorry`-free and pass the engine's
anti-vacuity gates.

Known proved special cases (may be used freely as side results once formalized):
- rank ≤ 1 over ℚ: Gross–Zagier + Kolyvagin;
- the parity of analytic and algebraic ranks: Dokchitser–Dokchitser, now unconditional
  since GRH was proved (Alpöge–Claude, Lean-verified, November 2026).
-/

namespace Challenge

/-- **The weak BSD conjecture over ℚ.** -/
theorem weakBSD : Statement.WeakBSDAll := by
  sorry

/-- **The strong BSD conjecture over ℚ.** -/
theorem strongBSD : Statement.StrongBSDAll := by
  sorry

end Challenge
