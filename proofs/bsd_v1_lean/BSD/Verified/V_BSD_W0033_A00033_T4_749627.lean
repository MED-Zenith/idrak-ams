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
/-!
# Attempt BSD_W0033_A00033

Higher-order algebraic-rank bound via Mordell–Weil finiteness, a
Kato–Kolyvagin/Kummer controlled-lattice input, and the general
finite-kernel lattice-rank estimate for finitely generated `ℤ`-modules.
-/

namespace BSD.Verified.Attempt_BSD_W0033_A00033

/-- Verified reduction of the higher-order inequality
`finrank ℤ E(ℚ) ≤ ord_{s=1} L(E,s)` to Mordell–Weil finiteness,
Kummer–Euler-system lattice control, and the finite-kernel rank estimate. -/
theorem higher_rank_le_order_of_mw_and_kummer_lattice
    (h_mw :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        Module.Finite ℤ E.Point)
    (h_kummer_lattice :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 →
        meromorphicOrderAt L 1 ≠ 1 →
        Module.Finite ℤ E.Point →
        ∃ (n : ℕ) (φ : E.Point →+ (Fin n → ℤ)),
          Finite φ.ker ∧
            ((n : ℤ) : WithTop ℤ) ≤ meromorphicOrderAt L 1)
    (h_lattice_rank :
      ∀ (M : Type) [AddCommGroup M],
        Module.Finite ℤ M →
        ∀ (n : ℕ) (φ : M →+ (Fin n → ℤ)),
          Finite φ.ker →
          (Module.finrank ℤ M : WithTop ℤ) ≤ ((n : ℤ) : WithTop ℤ)) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 ≠ 0 →
      meromorphicOrderAt L 1 ≠ 1 →
      (Module.finrank ℤ E.Point : WithTop ℤ) ≤ meromorphicOrderAt L 1 := by
  intro E _ L hL h0 h1
  have hMW : Module.Finite ℤ E.Point := h_mw E
  obtain ⟨n, φ, hker, hn⟩ := h_kummer_lattice E L hL h0 h1 hMW
  exact le_trans (h_lattice_rank E.Point hMW n φ hker) hn

end BSD.Verified.Attempt_BSD_W0033_A00033
