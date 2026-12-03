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
import BSD.Verified.V_BSD_W0055_A00055_T1_724966
/-!
# Reduction of the central normal form to finite order and local factorization

The continuation input is used to obtain finite central order; the local
normal-form input then supplies the pole-or-Taylor-multiplicity alternative.
-/

namespace BSD.Verified.Attempt_BSD_W0056_A00056

theorem normalized_punctured_central_jet_normal_form
    (h_finite_order :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
          meromorphicOrderAt L 1 ≠ ⊤)
    (h_local_normal_form :
      ∀ (L : ℂ → ℂ), Meromorphic L →
        meromorphicOrderAt L 1 ≠ ⊤ →
        meromorphicOrderAt L 1 ≠ 0 →
        meromorphicOrderAt L 1 ≠ 1 →
        meromorphicOrderAt L 1 < 0 ∨
          ∃ (q : ℕ) (L' : ℂ → ℂ),
            2 ≤ q ∧
            Filter.EventuallyEq
              (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L ∧
            AnalyticAt ℂ L' 1 ∧
            meromorphicOrderAt L 1 = (q : WithTop ℤ) ∧
            ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
              iteratedDeriv q L' 1 ≠ 0)) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 ≠ 0 →
      meromorphicOrderAt L 1 ≠ 1 →
      meromorphicOrderAt L 1 < 0 ∨
        ∃ (q : ℕ) (L' : ℂ → ℂ),
          2 ≤ q ∧
          Filter.EventuallyEq
            (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L ∧
          AnalyticAt ℂ L' 1 ∧
          meromorphicOrderAt L 1 = (q : WithTop ℤ) ∧
          ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
            iteratedDeriv q L' 1 ≠ 0) := by
  intro E hE L hL hzero hone
  exact h_local_normal_form L hL.1
    (h_finite_order E L hL) hzero hone

end BSD.Verified.Attempt_BSD_W0056_A00056
