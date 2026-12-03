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
/-!
# Positive quadratic height implies infinite order

A point of strictly positive height cannot be torsion when the height satisfies
the quadratic scaling law under integer multiplication.
-/

namespace BSD.Verified.Attempt_BSD_W0048_A00048

theorem positive_quadratic_height_forces_infinite_order :
    ∀ (M : Type) [AddCommGroup M] (h : M → ℝ),
      (∀ (n : ℤ) (Q : M), h (n • Q) = (n : ℝ) * (n : ℝ) * h Q) →
      ∀ P : M, 0 < h P → ∀ n : ℤ, n • P = 0 → n = 0 := by
  intro M _ h hscal P hP n hn
  by_contra hn_ne
  have hn_real : (n : ℝ) ≠ 0 := by
    exact_mod_cast hn_ne
  have hzero : h 0 = 0 := by
    simpa using hscal 0 P
  have hval : (n : ℝ) * (n : ℝ) * h P = 0 := by
    rw [← hscal n P, hn]
    exact hzero
  have hpos : 0 < (n : ℝ) * (n : ℝ) * h P :=
    mul_pos (mul_self_pos.mpr hn_real) hP
  exact (ne_of_gt hpos) hval

end BSD.Verified.Attempt_BSD_W0048_A00048
