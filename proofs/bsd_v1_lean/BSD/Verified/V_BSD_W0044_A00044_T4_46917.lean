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
/-!
# Weak Mordell–Weil over number fields via Kummer–Selmer 2-descent

The arithmetic 2-descent input is packaged as an injection from the two-quotient
`E(K)/2E(K)` into a finite Selmer target.  The purely algebraic finite-section
step then chooses one representative of each coset and writes every point as a
representative plus a double.  Base change to the two-division field and the
split-torsion S-unit bound are the arithmetic mechanisms discharging the first
interface.
-/

namespace BSD.Verified.Attempt_BSD_W0044_A00044

/-- Reduction of weak Mordell–Weil for doubling to the finite Kummer–Selmer
bound and the finite-two-quotient section lemma. -/
theorem weak_mordell_weil_finite_step1_of_kummer_selmer_descent
    (h_kummer_selmer :
      ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
        (E : WeierstrassCurve.Affine K) [E.IsElliptic],
        ∃ (B : AddSubgroup E.Point) (Sel : Type) (_ : Finite Sel)
          (κ : E.Point ⧸ B → Sel),
          Function.Injective κ ∧
            ∀ x : E.Point, x ∈ B ↔ ∃ R : E.Point, x = R + R)
    (h_finite_section :
      ∀ (A : Type) [AddCommGroup A] (B : AddSubgroup A) [Finite (A ⧸ B)],
        (∀ x : A, x ∈ B ↔ ∃ R : A, x = R + R) →
        ∃ S : Finset A, ∀ P : A, ∃ Q ∈ S, ∃ R : A, P = Q + (R + R)) :
    ∀ {K : Type} [Field K] [NumberField K] [DecidableEq K]
      (E : WeierstrassCurve.Affine K) [E.IsElliptic],
      ∃ S : Finset E.Point, ∀ P : E.Point, ∃ Q ∈ S, ∃ R : E.Point,
        P = Q + (R + R) := by
  intro K _ _ _ E _
  rcases h_kummer_selmer E with ⟨B, Sel, hSel, κ, hκ, hB⟩
  letI : Finite Sel := hSel
  letI : Finite (E.Point ⧸ B) := Finite.of_injective κ hκ
  exact h_finite_section E.Point B hB

end BSD.Verified.Attempt_BSD_W0044_A00044
