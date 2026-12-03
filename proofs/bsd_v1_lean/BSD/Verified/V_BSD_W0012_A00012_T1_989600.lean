import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
import BSD.Verified.V_BSD_W0007_A00007_T1_507667
import BSD.Verified.V_BSD_W0008_A00008_T1_95124
import BSD.Verified.V_BSD_W0009_A00009_T2_887118
import BSD.Verified.V_BSD_W0010_A00010_T1_421246
import BSD.Verified.V_BSD_W0011_A00011_T1_155203
namespace BSD.Verified.Attempt_BSD_W0012_A00012

/-- Mordell–Weil finite generation follows from weak Mordell–Weil modulo
 doubling, the naive-height package, and the general height-descent theorem. -/
theorem mordell_weil_of_weak_mordell_weil_and_height_descent
    (h_weak :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        ∃ S : Finset E.Point, ∀ P : E.Point,
          ∃ Q ∈ S, ∃ R : E.Point, P = Q + (R + R))
    (h_height :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        ∃ h : E.Point → ℝ,
          (∀ B : ℝ, {P : E.Point | h P ≤ B}.Finite) ∧
          (∃ c : ℝ, ∀ P : E.Point,
            4 * h P - c ≤ h (P + P)) ∧
          (∀ Q : E.Point, ∃ c : ℝ, ∀ P : E.Point,
            h (P + Q) ≤ 2 * h P + c))
    (h_descent :
      ∀ (M : Type) [AddCommGroup M] (h : M → ℝ),
        (∀ B : ℝ, {P : M | h P ≤ B}.Finite) →
        (∃ c : ℝ, ∀ P : M, 4 * h P - c ≤ h (P + P)) →
        (∀ Q : M, ∃ c : ℝ, ∀ P : M,
          h (P + Q) ≤ 2 * h P + c) →
        (∃ S : Finset M, ∀ P : M,
          ∃ Q ∈ S, ∃ R : M, P = Q + (R + R)) →
        Module.Finite ℤ M) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
      Module.Finite ℤ E.Point := by
  intro E _
  obtain ⟨h, h_northcott, h_doubling, h_add⟩ := h_height E
  exact h_descent E.Point h h_northcott h_doubling h_add (h_weak E)

end BSD.Verified.Attempt_BSD_W0012_A00012
