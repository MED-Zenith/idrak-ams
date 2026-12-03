import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
import BSD.Verified.V_BSD_W0007_A00007_T1_507667
namespace BSD.Verified.Attempt_BSD_W0008_A00008

/-- Kolyvagin's rank-zero finiteness conclusion, combined with the elementary
torsion property of finite additive groups, gives pointwise torsion of the
Mordell–Weil group whenever the continued L-function has order zero at `s = 1`. -/
theorem kolyvagin_torsion_of_finiteness
    (h_kolyvagin_finite :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 0 →
        Finite E.Point)
    (h_finite_group_torsion :
      ∀ (M : Type) [AddCommGroup M], Finite M →
        ∀ P : M, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 = 0 →
      ∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0 := by
  intro E _ L hL hOrder P
  exact h_finite_group_torsion E.Point
    (h_kolyvagin_finite E L hL hOrder) P

end BSD.Verified.Attempt_BSD_W0008_A00008
