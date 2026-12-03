import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
import BSD.Verified.V_BSD_W0007_A00007_T1_507667
import BSD.Verified.V_BSD_W0008_A00008_T1_95124
import BSD.Verified.V_BSD_W0009_A00009_T2_887118
import BSD.Verified.V_BSD_W0010_A00010_T1_421246
namespace BSD.Verified.Attempt_BSD_W0011_A00011

/-- Central nonvanishing gives finiteness of the Mordell–Weil group once
Kolyvagin's pointwise-torsion conclusion is combined with Mordell–Weil
finite generation and the elementary rank-zero finiteness criterion. -/
theorem kolyvagin_finiteness_of_torsion_and_mordell_weil
    (h_mordell_weil :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        Module.Finite ℤ E.Point)
    (h_kolyvagin_torsion :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        L 1 ≠ 0 →
        ∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0)
    (h_fg_finrank_zero_finite :
      ∀ (M : Type) [AddCommGroup M],
        Module.Finite ℤ M → Module.finrank ℤ M = 0 → Finite M) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      L 1 ≠ 0 →
      Finite E.Point := by
  intro E _ L hL hL1
  have h_torsion : ∀ P : E.Point, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0 :=
    h_kolyvagin_torsion E L hL hL1
  have h_rank : Module.finrank ℤ E.Point = 0 :=
    _root_.BSD.Verified.Attempt_BSD_W0007_A00007.torsion_finrank_zero
      E h_torsion
  exact h_fg_finrank_zero_finite E.Point (h_mordell_weil E) h_rank

end BSD.Verified.Attempt_BSD_W0011_A00011
