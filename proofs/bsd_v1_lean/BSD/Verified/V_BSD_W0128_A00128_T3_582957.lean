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
import BSD.Verified.V_BSD_W0056_A00056_T1_158252
import BSD.Verified.V_BSD_W0057_A00057_T1_478352
import BSD.Verified.V_BSD_W0058_A00058_T3_86225
import BSD.Verified.V_BSD_W0127_A00127_T1_551118
/-!
# Order-cases normal form for meromorphic order different from 0 and 1

Reduction of the locked node `SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER_STEP1`
(= `OrderCases` of `V_BSD_W0127_A00127`) to three standalone subgoals:
finiteness of the meromorphic order at `s = 1`, the pure order arithmetic
trichotomy on `WithTop ℤ`, and the analytic extraction of the central jet
from a meromorphic function of order `r ≥ 2`.
-/

namespace BSD.Verified.Attempt_BSD_W0128_A00128

open WeierstrassCurve WeierstrassCurve.Affine NumberField HasseWeil

/-- **Subgoal A (finiteness).**  A Hasse–Weil meromorphic continuation has
finite meromorphic order at the central point `s = 1`. -/
def OrderFinite : Prop :=
  ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
    HasseWeil.HasMeromorphicContinuation E L → meromorphicOrderAt L 1 ≠ ⊤

/-- **Subgoal B (order arithmetic).**  A finite meromorphic order different from
`0` and `1` is either negative or a natural number `r ≥ 2`. -/
def OrderArith : Prop :=
  ∀ (L : ℂ → ℂ),
    meromorphicOrderAt L 1 ≠ ⊤ →
    meromorphicOrderAt L 1 ≠ 0 →
    meromorphicOrderAt L 1 ≠ 1 →
    meromorphicOrderAt L 1 < 0 ∨
      ∃ r : ℕ, 2 ≤ r ∧ meromorphicOrderAt L 1 = (r : WithTop ℤ)

/-- **Subgoal C (analytic jet extraction).**  A meromorphic function whose order
at `1` equals `r ≥ 2` is analytic at `1` with a zero of exact order `r`, i.e.
carries the central jet `CentralJet L r`. -/
def AnalyticJet : Prop :=
  ∀ (L : ℂ → ℂ), Meromorphic L → ∀ r : ℕ, 2 ≤ r →
    meromorphicOrderAt L 1 = (r : WithTop ℤ) →
    BSD.Verified.Attempt_BSD_W0036_A00036.CentralJet L r

/-- **Reduction theorem.**  The three subgoals imply the locked order-cases
normal form. -/
theorem order_cases_normal_form_of_finite_order_arith_and_jet
    (hA : OrderFinite) (hB : OrderArith) (hC : AnalyticJet) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 ≠ 0 →
      meromorphicOrderAt L 1 ≠ 1 →
      meromorphicOrderAt L 1 < 0 ∨
        ∃ r : ℕ, 2 ≤ r ∧ meromorphicOrderAt L 1 = (r : WithTop ℤ) ∧
          BSD.Verified.Attempt_BSD_W0036_A00036.CentralJet L r := by
  intro E _ L hL h0 h1
  rcases hB L (hA E L hL) h0 h1 with hneg | ⟨r, hr2, hr⟩
  · exact Or.inl hneg
  · exact Or.inr ⟨r, hr2, hr, hC L hL.1 r hr2 hr⟩

end BSD.Verified.Attempt_BSD_W0128_A00128
