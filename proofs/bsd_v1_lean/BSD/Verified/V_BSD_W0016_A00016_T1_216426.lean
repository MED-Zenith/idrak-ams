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
namespace BSD.Verified.Attempt_BSD_W0016_A00016

/-- Kolyvagin's rank-zero Euler-system bound, together with the general
rank-to-torsion criterion for abelian groups, gives pointwise torsion from
nonvanishing of the continued Hasse–Weil L-function at the central point. -/
theorem kolyvagin_pointwise_torsion_of_rank_zero
    (h_kolyvagin_rank_zero :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        L 1 ≠ 0 →
        Module.rank ℤ E.Point = 0)
    (h_rank_zero_torsion :
      ∀ (M : Type) [AddCommGroup M],
        Module.rank ℤ M = 0 →
        ∀ P : M, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      L 1 ≠ 0 →
      ∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0 := by
  intro E _ L hL hL1 P
  exact h_rank_zero_torsion E.Point
    (h_kolyvagin_rank_zero E L hL hL1) P

end BSD.Verified.Attempt_BSD_W0016_A00016
