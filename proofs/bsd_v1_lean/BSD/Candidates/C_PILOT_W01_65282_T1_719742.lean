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
import BSD.Verified.V_BSD_W0056_A00056_T1_158252
import BSD.Verified.V_BSD_W0057_A00057_T1_478352
import BSD.Verified.V_BSD_W0058_A00058_T3_86225
import BSD.Verified.V_BSD_W0127_A00127_T1_551118
import BSD.Verified.V_BSD_W0128_A00128_T3_582957
import BSD.Verified.V_BSD_W0134_A00134_T1_489507
import BSD.Verified.V_PILOT_W01_43908_T1_963416
import BSD.Verified.V_BSD_W0055_A00055_T1_724966

/-!
Order-one Kolyvagin rank bound: direct application of the verified
Kummer-lattice/order-comparison lemma.
-/

namespace BSD.Verified.Attempt_PILOT_W01_65282

theorem order_one_kolyvagin_rank_bound
    (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ)
    (hL : HasseWeil.HasMeromorphicContinuation E L)
    (horder : meromorphicOrderAt L 1 = 1)
    (hMW : Module.Finite ℤ E.Point) :
    Module.finrank ℤ E.Point ≤ 1 := by
  exact BSD.Verified.Attempt_BSD_W0055_A00055.kummer_lattice_bound_of_detector_and_order_comparison
    E L hL horder hMW

end BSD.Verified.Attempt_PILOT_W01_65282
