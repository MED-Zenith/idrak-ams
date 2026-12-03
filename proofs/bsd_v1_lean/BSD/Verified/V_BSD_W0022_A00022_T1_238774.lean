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
/-!
# Rank-one weak BSD reduction

The analytic-order-one case is reduced to Gross–Zagier nonvanishing of a
Heegner point, the Kolyvagin rank upper bound together with Mordell–Weil
finite generation, and the resulting abstract rank-one algebra lemma.
-/

namespace BSD.Verified.Attempt_BSD_W0022_A00022

/-- Gross–Zagier supplies the lower bound through a non-torsion point, while
Kolyvagin and Mordell–Weil supply finite generation and the upper bound. -/
theorem weak_bsd_order_one_of_heegner_kolyvagin
    (h_heegner :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 1 →
        ∃ P : E.Point, ∀ n : ℤ, n • P = 0 → n = 0)
    (h_kolyvagin :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 1 →
        Module.Finite ℤ E.Point ∧ Module.finrank ℤ E.Point ≤ 1)
    (h_rank_one_algebra :
      ∀ (M : Type) [AddCommGroup M],
        Module.Finite ℤ M →
        Module.finrank ℤ M ≤ 1 →
        (∃ P : M, ∀ n : ℤ, n • P = 0 → n = 0) →
        Module.finrank ℤ M = 1) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 = 1 →
      Module.finrank ℤ E.Point = 1 := by
  intro E _ L hL horder
  obtain ⟨hfinite, hupper⟩ := h_kolyvagin E L hL horder
  exact h_rank_one_algebra E.Point hfinite hupper (h_heegner E L hL horder)

end BSD.Verified.Attempt_BSD_W0022_A00022
