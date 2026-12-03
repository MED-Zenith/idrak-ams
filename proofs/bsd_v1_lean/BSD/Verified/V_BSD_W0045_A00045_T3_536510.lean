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
/-!
# Weil heights and descent

This module reduces the Weil-height descent package to the naive-height
estimates and the Tate dyadic-limit construction of the canonical height.
-/

namespace BSD.Verified.Attempt_BSD_W0045_A00045

/-- The naive-height estimates and Tate canonicalization imply the height
package required for the Mordell–Weil descent. -/
theorem height_descent_of_naive_estimates_and_tate_limit
    (h_naive :
      ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
        (E : WeierstrassCurve.Affine K) [E.IsElliptic],
        ∃ h₀ : E.Point → ℝ,
          (∀ P : E.Point, 0 ≤ h₀ P) ∧
          (∀ B : ℝ, {P : E.Point | h₀ P ≤ B}.Finite) ∧
          (∃ C : ℝ, ∀ P : E.Point, |h₀ (P + P) - 4 * h₀ P| ≤ C) ∧
          (∃ C : ℝ, ∀ P Q : E.Point,
            h₀ (P + Q) + h₀ (P - Q) ≤ 2 * h₀ P + 2 * h₀ Q + C))
    (h_tate :
      ∀ {M : Type} [AddCommGroup M] (h₀ : M → ℝ),
        (∀ P : M, 0 ≤ h₀ P) →
        (∃ C : ℝ, ∀ P : M, |h₀ (P + P) - 4 * h₀ P| ≤ C) →
        (∃ C : ℝ, ∀ P Q : M,
          h₀ (P + Q) + h₀ (P - Q) ≤ 2 * h₀ P + 2 * h₀ Q + C) →
        ∃ h : M → ℝ,
          (∀ P : M, 0 ≤ h P) ∧
          (∃ C : ℝ, ∀ P : M, |h P - h₀ P| ≤ C) ∧
          (∀ P : M, h (P + P) = 4 * h P) ∧
          (∀ P Q : M,
            h (P + Q) + h (P - Q) ≤ 2 * h P + 2 * h Q)) :
    ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
      (E : WeierstrassCurve.Affine K) [E.IsElliptic],
      ∃ h : E.Point → ℝ,
        (∀ B : ℝ, {P : E.Point | h P ≤ B}.Finite) ∧
        (∃ c : ℝ, ∀ P : E.Point, 4 * h P - c ≤ h (P + P)) ∧
        (∀ Q : E.Point, ∃ c : ℝ, ∀ P : E.Point,
          h (P + Q) ≤ 2 * h P + c) := by
  intro K _ _ _ E _
  obtain ⟨h₀, hh₀_nonneg, hh₀_north, hh₀_dup, hh₀_par⟩ := h_naive E
  obtain ⟨h, hh_nonneg, ⟨C, hh_close⟩, hh_dup, hh_par_upper⟩ :=
    h_tate h₀ hh₀_nonneg hh₀_dup hh₀_par
  have hh_par : ∀ P Q : E.Point,
      h (P + Q) + h (P - Q) = 2 * h P + 2 * h Q := by
    intro P Q
    apply le_antisymm (hh_par_upper P Q)
    have h' := hh_par_upper (P + Q) (P - Q)
    have e₁ : P + Q + (P - Q) = P + P := by abel
    have e₂ : P + Q - (P - Q) = Q + Q := by abel
    rw [e₁, e₂, hh_dup P, hh_dup Q] at h'
    linarith
  refine ⟨h, ?_, ?_, ?_⟩
  · intro B
    refine (hh₀_north (B + C)).subset ?_
    intro P hP
    have hP' : h P ≤ B := by
      simpa only [Set.mem_setOf_eq] using hP
    have hclose : h₀ P ≤ h P + C := by
      have h₁ := (abs_le.mp (hh_close P)).1
      linarith
    have hP'' : h₀ P ≤ B + C := by linarith
    simpa only [Set.mem_setOf_eq] using hP''
  · refine ⟨0, ?_⟩
    intro P
    have h' := hh_dup P
    linarith
  · intro Q
    refine ⟨2 * h Q, ?_⟩
    intro P
    have h' := hh_par P Q
    have h'' := hh_nonneg (P - Q)
    linarith

end BSD.Verified.Attempt_BSD_W0045_A00045
