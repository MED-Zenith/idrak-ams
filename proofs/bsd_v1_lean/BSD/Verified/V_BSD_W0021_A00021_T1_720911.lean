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
/-!
# Mordell–Weil over number fields by 2-descent and height descent

Weak Mordell–Weil for doubling and the standard Weil-height estimates imply
finite generation of the Mordell–Weil group over every number field.
-/

namespace BSD.Verified.Attempt_BSD_W0021_A00021

/-- Reduction of Mordell–Weil finite generation over a number field to weak
Mordell–Weil for multiplication by two and the Weil-height descent package. -/
theorem mordell_weil_finite_of_two_descent_and_height
    (h_weak : ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
      (E : WeierstrassCurve.Affine K) [E.IsElliptic],
      ∃ S : Finset E.Point, ∀ P : E.Point,
        ∃ Q ∈ S, ∃ R : E.Point, P = Q + (R + R))
    (h_height : ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
      (E : WeierstrassCurve.Affine K) [E.IsElliptic],
      ∃ h : E.Point → ℝ,
        (∀ B : ℝ, {P : E.Point | h P ≤ B}.Finite) ∧
        (∃ c : ℝ, ∀ P : E.Point, 4 * h P - c ≤ h (P + P)) ∧
        (∀ Q : E.Point, ∃ c : ℝ, ∀ P : E.Point,
          h (P + Q) ≤ 2 * h P + c)) :
    ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
      (E : WeierstrassCurve.Affine K) [E.IsElliptic],
      Module.Finite ℤ E.Point := by
  intro K _ _ _ E _
  rcases h_height E with ⟨h, h_northcott, h_double, h_add⟩
  exact _root_.BSD.Verified.Attempt_BSD_W0015_A00015.abstract_height_descent
    E.Point h h_northcott h_double h_add (h_weak E)

end BSD.Verified.Attempt_BSD_W0021_A00021
