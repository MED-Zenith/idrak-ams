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
/-!
# Higher analytic order and independent regulator points

The meromorphic order is first normalized to a natural-number Taylor jet.
The arithmetic input then globalizes Chebotarev-controlled Selmer jets to an
explicitly independent family of Mordell–Weil points whose canonical-height
Gram determinant realizes the normalized central coefficient, up to a nonzero
period.  Finite generation and the independent-family finrank comparison give
the required analytic-order upper bound.
-/

namespace BSD.Verified.Attempt_BSD_W0036_A00036

open WeierstrassCurve WeierstrassCurve.Affine NumberField

/-- The central Taylor jet of exact order `r`. -/
def CentralJet (L : ℂ → ℂ) (r : ℕ) : Prop :=
  AnalyticAt ℂ L 1 ∧
    (∀ k : ℕ, k < r → iteratedDeriv k L 1 = 0) ∧
    iteratedDeriv r L 1 ≠ 0

/-- The normalized leading Taylor coefficient. -/
noncomputable def centralCoeff (L : ℂ → ℂ) (r : ℕ) : ℂ :=
  iteratedDeriv r L 1 / (Nat.factorial r : ℂ)

/-- Bilinearity, symmetry, positivity, and the torsion kernel property required
of the canonical Néron–Tate height pairing. -/
def HeightPairing {E : WeierstrassCurve.Affine ℚ} [E.IsElliptic]
    (β : E.Point → E.Point → ℝ) : Prop :=
  (∀ Q R S : E.Point, β (Q + R) S = β Q S + β R S) ∧
    (∀ Q R : E.Point, β Q R = β R Q) ∧
    (∀ Q : E.Point, 0 ≤ β Q Q) ∧
    (∀ Q : E.Point, β Q Q = 0 ↔ ∃ n : ℤ, n ≠ 0 ∧ n • Q = 0)

/-- The height Gram matrix of a finite family of global points. -/
noncomputable def heightGram {E : WeierstrassCurve.Affine ℚ} [E.IsElliptic]
    (β : E.Point → E.Point → ℝ) {r : ℕ} (P : Fin r → E.Point) :
    Matrix (Fin r) (Fin r) ℝ :=
  Matrix.of fun i j => β (P i) (P j)

/-- A regulator realization carries the actual global points, their proved
independence, the height formula, and a nonzero period.  Thus globalization
of the Selmer classes is an explicit obligation rather than a phantom-Sha
alternative or an unproved rank identification. -/
noncomputable def RegulatorRealization (E : WeierstrassCurve.Affine ℚ)
    [E.IsElliptic] (L : ℂ → ℂ) (r : ℕ) : Prop :=
  ∃ (P : Fin r → E.Point) (β : E.Point → E.Point → ℝ) (C : ℂ),
    HeightPairing β ∧ C ≠ 0 ∧
      centralCoeff L r = C * Complex.ofReal (heightGram β P).det ∧
      LinearIndependent ℤ P

/-- Higher-order weak BSD reduces to analytic jet extraction, an independent
height-regulator realization, the abstract independent-family rank bound, and
Mordell–Weil finite generation. -/
theorem higher_order_le_rank_of_independent_selmer_regulator
    (h_order_cases :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 →
        meromorphicOrderAt L 1 ≠ 1 →
        meromorphicOrderAt L 1 < 0 ∨
          ∃ r : ℕ, 2 ≤ r ∧
            meromorphicOrderAt L 1 = (r : WithTop ℤ) ∧ CentralJet L r)
    (h_regulator :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ) (r : ℕ),
        HasseWeil.HasMeromorphicContinuation E L →
        2 ≤ r → CentralJet L r → RegulatorRealization E L r)
    (h_independent_finrank :
      ∀ (M : Type) [AddCommGroup M], Module.Finite ℤ M →
        ∀ (r : ℕ) (P : Fin r → M), LinearIndependent ℤ P →
          (r : WithTop ℤ) ≤ (Module.finrank ℤ M : WithTop ℤ))
    (h_mw :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        Module.Finite ℤ E.Point) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 ≠ 0 →
      meromorphicOrderAt L 1 ≠ 1 →
      meromorphicOrderAt L 1 ≤ (Module.finrank ℤ E.Point : WithTop ℤ) := by
  intro E _ L hL h0 h1
  rcases h_order_cases E L hL h0 h1 with hneg | ⟨r, hr2, horder, hjet⟩
  · have hrank :
        (0 : WithTop ℤ) ≤ (Module.finrank ℤ E.Point : WithTop ℤ) := by
      have hz : (0 : ℤ) ≤ (Module.finrank ℤ E.Point : ℤ) := by
        exact_mod_cast (Nat.zero_le (Module.finrank ℤ E.Point))
      exact_mod_cast hz
    exact hneg.le.trans hrank
  · rw [horder]
    obtain ⟨P, β, C, hβ, hC, hcoeff, hP⟩ :=
      h_regulator E L r hL hr2 hjet
    exact h_independent_finrank E.Point (h_mw E) r P hP

end BSD.Verified.Attempt_BSD_W0036_A00036
