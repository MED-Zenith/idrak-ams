import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
import BSD.Verified.V_BSD_W0007_A00007_T1_507667
import BSD.Verified.V_BSD_W0008_A00008_T1_95124
import BSD.Verified.V_BSD_W0009_A00009_T2_887118
namespace BSD.Verified.Attempt_BSD_W0010_A00010

/-- Kolyvagin's nonvanishing finiteness theorem, followed by the vanishing of
the integral rank of every finite additive group, gives algebraic rank zero. -/
theorem kolyvagin_rank_zero_of_nonvanishing_finiteness
    (h_kolyvagin_finite :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        L 1 ≠ 0 →
        Finite E.Point)
    (h_finite_finrank_zero :
      ∀ (M : Type) [AddCommGroup M],
        Finite M → Module.finrank ℤ M = 0) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      L 1 ≠ 0 →
      Module.finrank ℤ E.Point = 0 := by
  intro E _ L hL hL1
  exact h_finite_finrank_zero E.Point
    (h_kolyvagin_finite E L hL hL1)

end BSD.Verified.Attempt_BSD_W0010_A00010
