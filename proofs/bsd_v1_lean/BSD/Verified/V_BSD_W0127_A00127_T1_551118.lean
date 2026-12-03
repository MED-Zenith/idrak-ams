import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
import BSD.Verified.V_BSD_W0007_A00007_T1_507667
import BSD.Verified.V_BSD_W0008_A00008_T1_95124
import BSD.Verified.V_BSD_W0009_A00009_T2_887118
import BSD.Verified.V_BSD_W0010_A00010_T1_421246
import BSD.Verified.V_BSD_W0011_A00011_T1_155203
import BSD.Verified.V_BSD_W0012_A00012_T1_989600
import BSD.Verified.V_BSD_W0015_A00015_T2_565331
import BSD.Verified.V_BSD_W0016_A00016_T1_216426
import BSD.Verified.V_BSD_W0018_A00018_T1_954969
import BSD.Verified.V_BSD_W0020_A00020_T1_113767
import BSD.Verified.V_BSD_W0021_A00021_T1_720911
import BSD.Verified.V_BSD_W0022_A00022_T1_238774
import BSD.Verified.V_BSD_W0031_A00031_T4_761207
import BSD.Verified.V_BSD_W0032_A00032_T1_963543
import BSD.Verified.V_BSD_W0033_A00033_T4_749627
import BSD.Verified.V_BSD_W0036_A00036_T2_794030
import BSD.Verified.V_BSD_W0037_A00037_T1_118027
import BSD.Verified.V_BSD_W0042_A00042_T4_124202
import BSD.Verified.V_BSD_W0043_A00043_T1_479271
import BSD.Verified.V_BSD_W0044_A00044_T4_46917
import BSD.Verified.V_BSD_W0045_A00045_T3_536510
import BSD.Verified.V_BSD_W0047_A00047_T2_484556
import BSD.Verified.V_BSD_W0048_A00048_T1_855744
import BSD.Verified.V_BSD_W0052_A00052_T2_724652
import BSD.Verified.V_BSD_W0053_A00053_T1_234739
import BSD.Verified.V_BSD_W0055_A00055_T1_724966
import BSD.Verified.V_BSD_W0056_A00056_T1_158252
import BSD.Verified.V_BSD_W0057_A00057_T1_478352
import BSD.Verified.V_BSD_W0058_A00058_T3_86225
/-!
# Higher-order analytic order ≤ algebraic rank (order ≠ 0, 1)

Reduction of the locked node `SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER` to the
verified Selmer/regulator bridge
`BSD.Verified.Attempt_BSD_W0036_A00036.higher_order_le_rank_of_independent_selmer_regulator`,
whose conclusion is *exactly* the locked statement.  The three genuine arithmetic
inputs (punctured-jet order cases, regulator realization, Mordell–Weil finiteness)
are isolated as standalone subgoals; the lattice-rank hypothesis is discharged
directly by the already-verified `finrank_lower_bound_of_linearIndependent`.
-/

namespace BSD.Verified.Attempt_BSD_W0127_A00127

open WeierstrassCurve WeierstrassCurve.Affine NumberField HasseWeil

/-- **Subgoal 1 (order cases).**  For a meromorphic continuation `L` with
`meromorphicOrderAt L 1 ≠ 0, 1`, either the order is negative, or it is a positive
natural number `r ≥ 2` carrying a nonzero central jet `CentralJet L r`. -/
def OrderCases : Prop :=
  ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
    HasseWeil.HasMeromorphicContinuation E L →
    meromorphicOrderAt L 1 ≠ 0 → meromorphicOrderAt L 1 ≠ 1 →
    meromorphicOrderAt L 1 < 0 ∨
      ∃ r : ℕ, 2 ≤ r ∧ meromorphicOrderAt L 1 = (r : WithTop ℤ) ∧
        BSD.Verified.Attempt_BSD_W0036_A00036.CentralJet L r

/-- **Subgoal 2 (regulator realization).**  A nonzero central jet of order `r ≥ 2`
produces a nondegenerate regulator Gram form on `r` independent points. -/
def RegulatorStep : Prop :=
  ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ) (r : ℕ),
    HasseWeil.HasMeromorphicContinuation E L → 2 ≤ r →
    BSD.Verified.Attempt_BSD_W0036_A00036.CentralJet L r →
    BSD.Verified.Attempt_BSD_W0036_A00036.RegulatorRealization E L r

/-- **Subgoal 3 (Mordell–Weil over ℚ).**  The Mordell–Weil group of every elliptic
curve over ℚ is a finitely generated ℤ-module. -/
def MordellWeilRat : Prop :=
  ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], Module.Finite ℤ E.Point

/-- **Reduction theorem.**  The three subgoals imply the locked node
`SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER`, via the verified Selmer/regulator bridge
`higher_order_le_rank_of_independent_selmer_regulator` (whose lattice-rank input is
supplied by `finrank_lower_bound_of_linearIndependent`). -/
theorem higher_order_le_rank_of_selmer_regulator
    (h_order_cases : OrderCases)
    (h_regulator : RegulatorStep)
    (h_mw : MordellWeilRat) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 ≠ 0 → meromorphicOrderAt L 1 ≠ 1 →
      meromorphicOrderAt L 1 ≤ (Module.finrank ℤ E.Point : WithTop ℤ) := by
  intro E _ L hL h0 h1
  exact
    BSD.Verified.Attempt_BSD_W0036_A00036.higher_order_le_rank_of_independent_selmer_regulator
      h_order_cases h_regulator
      BSD.Verified.Attempt_BSD_W0037_A00037.finrank_lower_bound_of_linearIndependent
      h_mw E L hL h0 h1

end BSD.Verified.Attempt_BSD_W0127_A00127
