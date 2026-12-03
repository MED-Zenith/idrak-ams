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
namespace BSD.Verified.Attempt_BSD_W0015_A00015

/-- Abstract height descent: Northcott finiteness, the doubling and translation
estimates, and finiteness modulo doubling imply finite generation. -/
theorem abstract_height_descent
    (M : Type) [AddCommGroup M] (h : M → ℝ)
    (h_northcott : ∀ B : ℝ, {P : M | h P ≤ B}.Finite)
    (h_double : ∃ c : ℝ, ∀ P : M, 4 * h P - c ≤ h (P + P))
    (h_add : ∀ Q : M, ∃ c : ℝ, ∀ P : M,
      h (P + Q) ≤ 2 * h P + c)
    (h_weak : ∃ S : Finset M, ∀ P : M,
      ∃ Q ∈ S, ∃ R : M, P = Q + (R + R)) :
    Module.Finite ℤ M := by
  classical
  obtain ⟨c, hc⟩ := h_double
  choose k hk using h_add
  obtain ⟨S, hS⟩ := h_weak

  let A : ℝ := ∑ Q ∈ S, (|k Q| + |k (-Q)|)
  have htrans (Q : M) (hQ : Q ∈ S) (P : M) :
      h (P + -Q) ≤ 2 * h P + A := by
    have hbound : |k Q| + |k (-Q)| ≤ A := by
      dsimp [A]
      exact Finset.single_le_sum
        (fun i _ =>
          add_nonneg (abs_nonneg (k i)) (abs_nonneg (k (-i)))) hQ
    have hkQ : k (-Q) ≤ |k Q| + |k (-Q)| := by
      have h₁ : k (-Q) ≤ |k (-Q)| := le_abs_self _
      have h₂ : 0 ≤ |k Q| := abs_nonneg _
      linarith
    have hmain := hk (-Q) P
    linarith

  let D : ℝ := A + c
  let B : ℝ := |D| + 2

  obtain ⟨a, ha⟩ := ((h_northcott (h 0)).image h).bddBelow
  have ha_zero : a ≤ h 0 := by
    apply ha
    exact ⟨0, by simp, rfl⟩
  have ha_le (P : M) : a ≤ h P := by
    by_cases hP : h P ≤ h 0
    · exact ha ⟨P, hP, rfl⟩
    · exact ha_zero.trans (not_le.mp hP).le

  let T : Finset M := S ∪ (h_northcott B).toFinset

  have h_ind : ∀ n : ℕ, ∀ P : M, ⌈h P - a⌉₊ = n →
      P ∈ Submodule.span ℤ (T : Set M) := by
    intro n
    induction n using Nat.strong_induction_on with
    | h n ih =>
      intro P hPn
      by_cases hsmall : h P ≤ B
      · apply Submodule.subset_span
        simp [T, hsmall]
      · have hBP : B < h P := lt_of_not_ge hsmall
        obtain ⟨Q, hQ, R, hPR⟩ := hS P
        have hPQ : P + -Q = R + R := by
          rw [hPR]
          abel
        have hadd := htrans Q hQ P
        rw [hPQ] at hadd
        have hfour : 4 * h R ≤ 2 * h P + D := by
          have hd := hc R
          dsimp [D]
          linarith
        have hstep : h R ≤ h P - 1 := by
          have hD : D ≤ |D| := le_abs_self D
          have hD0 : 0 ≤ |D| := abs_nonneg D
          dsimp [B] at hBP
          linarith
        have hRlt : ⌈h R - a⌉₊ < n := by
          rw [← hPn]
          have hpa : 1 ≤ h P - a := by
            have haR := ha_le R
            linarith
          have hple : h P - a ≤ (⌈h P - a⌉₊ : ℝ) := Nat.le_ceil _
          have hpos : 0 < ⌈h P - a⌉₊ := by
            by_contra hn
            have hz : ⌈h P - a⌉₊ = 0 := by omega
            rw [hz] at hple
            norm_num at hple
            linarith
          have hrle : h R - a ≤ ((⌈h P - a⌉₊ - 1 : ℕ) : ℝ) := by
            have hcast : ((⌈h P - a⌉₊ - 1 : ℕ) : ℝ) =
                (⌈h P - a⌉₊ : ℝ) - 1 := by
              rw [Nat.cast_sub (by omega : 1 ≤ ⌈h P - a⌉₊)]
              norm_num
            rw [hcast]
            linarith
          have hceil_le : ⌈h R - a⌉₊ ≤ ⌈h P - a⌉₊ - 1 :=
            (Nat.ceil_le).2 hrle
          omega
        have hRrec : R ∈ Submodule.span ℤ (T : Set M) :=
          ih _ hRlt R rfl
        have hQspan : Q ∈ Submodule.span ℤ (T : Set M) := by
          apply Submodule.subset_span
          simp [T, hQ]
        rw [hPR]
        exact add_mem hQspan (add_mem hRrec hRrec)

  refine ⟨⟨T, ?_⟩⟩
  apply top_unique
  intro P _
  exact h_ind ⌈h P - a⌉₊ P rfl

end BSD.Verified.Attempt_BSD_W0015_A00015
