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
/-!
# Analytic order bounded by Mordell–Weil rank

The proof reduces the locked inequality to order-one arithmetic, a normalized
punctured central-jet normal form, independent Mordell–Weil jet classes, and
finite generation.  The punctured-neighborhood filter is the root-level
`nhdsWithin`.
-/

namespace BSD.Verified.Attempt_BSD_W0042_A00042

theorem analyticOrder_le_rank_of_central_jet_gram
    (h_rank_one : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 1 → Module.finrank ℤ E.Point = 1)
    (h_order_normal_form : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 → meromorphicOrderAt L 1 ≠ 1 →
        meromorphicOrderAt L 1 < 0 ∨
          ∃ (q : ℕ) (L' : ℂ → ℂ), 2 ≤ q ∧
            Filter.EventuallyEq
              (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L ∧
            AnalyticAt ℂ L' 1 ∧
            meromorphicOrderAt L 1 = (q : WithTop ℤ) ∧
            ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
              iteratedDeriv q L' 1 ≠ 0))
    (h_jet_gram_points : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L L' : ℂ → ℂ) (q : ℕ),
      HasseWeil.HasMeromorphicContinuation E L →
      Filter.EventuallyEq
        (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L →
      AnalyticAt ℂ L' 1 → 2 ≤ q →
      ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
        iteratedDeriv q L' 1 ≠ 0) →
      ∃ P : Fin q → E.Point, LinearIndependent ℤ P)
    (h_mw : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
      Module.Finite ℤ E.Point) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≤ (Module.finrank ℤ E.Point : WithTop ℤ) := by
  intro E _ L hL
  by_cases h0 : meromorphicOrderAt L 1 = 0
  · rw [h0]
    exact_mod_cast (Nat.zero_le (Module.finrank ℤ E.Point))
  · by_cases h1 : meromorphicOrderAt L 1 = 1
    · have hr : Module.finrank ℤ E.Point = 1 := h_rank_one E L hL h1
      rw [h1, hr]
      simp
    · rcases h_order_normal_form E L hL h0 h1 with
        hneg | ⟨q, L', hq, hgerm, hanalytic, hord, hjet⟩
      · have hz : (0 : WithTop ℤ) ≤
            (Module.finrank ℤ E.Point : WithTop ℤ) := by
          exact_mod_cast (Nat.zero_le (Module.finrank ℤ E.Point))
        exact hneg.le.trans hz
      · obtain ⟨P, hP⟩ :=
          h_jet_gram_points E L L' q hL hgerm hanalytic hq hjet
        have hqr : (q : WithTop ℤ) ≤
            (Module.finrank ℤ E.Point : WithTop ℤ) :=
          BSD.Verified.Attempt_BSD_W0037_A00037.finrank_lower_bound_of_linearIndependent
            E.Point (h_mw E) q P hP
        rw [hord]
        exact hqr

end BSD.Verified.Attempt_BSD_W0042_A00042
