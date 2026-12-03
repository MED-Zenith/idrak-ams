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
/-!
# Rank–order dispatcher for the direct weak-BSD front

The one-sided comparison between Mordell–Weil rank and analytic order is
split according to whether the order at `s = 1` is zero, one, or different
from both.  The first two branches use their respective rank formulas; the
remaining branch is the higher-order Kummer–Selmer/height-jet estimate.
-/

namespace BSD.Verified.Attempt_BSD_W0043_A00043

/-- The rank is at most the analytic order, given the two low-order rank
formulas and the higher-order Kummer–Selmer/Rallis–Néron bound. -/
theorem rank_le_order_of_order_zero_one_higher
    (h_order_zero : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 0 → Module.finrank ℤ E.Point = 0)
    (h_order_one : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 1 → Module.finrank ℤ E.Point = 1)
    (h_higher : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 → meromorphicOrderAt L 1 ≠ 1 →
          (Module.finrank ℤ E.Point : WithTop ℤ) ≤ meromorphicOrderAt L 1) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
        (Module.finrank ℤ E.Point : WithTop ℤ) ≤ meromorphicOrderAt L 1 := by
  intro E _ L hL
  by_cases h0 : meromorphicOrderAt L 1 = 0
  · have hrank : Module.finrank ℤ E.Point = 0 :=
      h_order_zero E L hL h0
    simp [hrank, h0]
  · by_cases h1 : meromorphicOrderAt L 1 = 1
    · have hrank : Module.finrank ℤ E.Point = 1 :=
        h_order_one E L hL h1
      simp [hrank, h1]
    · exact h_higher E L hL h0 h1

end BSD.Verified.Attempt_BSD_W0043_A00043
