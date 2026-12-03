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
/-!
# A direct weak-BSD front through two-sided rank comparisons

Analytic continuation supplies the meromorphic function required by weak BSD.
The two one-sided comparisons between its order at `s = 1` and the
Mordell–Weil rank yield the required equality by order antisymmetry.
-/

namespace BSD.Verified.Attempt_BSD_W0020_A00020

/-- Weak BSD follows from analytic continuation together with both one-sided
comparisons of analytic order and Mordell–Weil rank. -/
theorem weakBSDAll_of_analyticContinuation_and_rank_comparisons
    (h_cont : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
      ∃ L : ℂ → ℂ, HasseWeil.HasAnalyticContinuation E L)
    (h_order_le_rank : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≤ (Module.finrank ℤ E.Point : WithTop ℤ))
    (h_rank_le_order : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        (Module.finrank ℤ E.Point : WithTop ℤ) ≤ meromorphicOrderAt L 1) :
    _root_.Statement.WeakBSDAll := by
  intro E _
  obtain ⟨L, hL⟩ := h_cont E
  have hmer : HasseWeil.HasMeromorphicContinuation E L :=
    hL.hasMeromorphicContinuation
  refine ⟨L, hmer, ?_⟩
  exact le_antisymm (h_order_le_rank E L hmer) (h_rank_le_order E L hmer)

end BSD.Verified.Attempt_BSD_W0020_A00020
