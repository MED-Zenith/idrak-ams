import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
/-!
# Pointwise torsion forces Mordell–Weil finrank zero

A module over `ℤ` whose elements are all torsion has rank zero, and hence
its finrank is also zero.
-/

namespace BSD.Verified.Attempt_BSD_W0007_A00007

/-- A pointwise-torsion Mordell–Weil group has `ℤ`-finrank zero. -/
theorem torsion_finrank_zero :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
      (∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0) →
      Module.finrank ℤ E.Point = 0 := by
  intro E _ hTorsion
  have hrank : Module.rank ℤ E.Point = 0 :=
    rank_eq_zero_iff.mpr hTorsion
  exact Module.finrank_eq_zero_of_rank_eq_zero hrank

end BSD.Verified.Attempt_BSD_W0007_A00007
