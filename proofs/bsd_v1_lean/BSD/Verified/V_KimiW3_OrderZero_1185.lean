import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
namespace BSD.Verified.Attempt_BSD_W0003_A00003

/-- Analytic order zero gives algebraic rank zero once Kolyvagin's
pointwise-torsion conclusion is combined with torsion-to-finrank descent. -/
theorem weak_bsd_order_zero_of_kolyvagin_torsion
    (h_kolyvagin :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 0 →
        ∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0)
    (h_torsion_finrank :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        (∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0) →
        Module.finrank ℤ E.Point = 0) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 = 0 →
      Module.finrank ℤ E.Point = 0 := by
  intro E hE L hL hOrder
  exact h_torsion_finrank E (h_kolyvagin E L hL hOrder)

end BSD.Verified.Attempt_BSD_W0003_A00003
