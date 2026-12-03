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
import BSD.Verified.V_BSD_W0128_A00128_T3_582957
/-!
# Kato–Kolyvagin Kummer lattice bound

The higher-order Kummer estimate is reduced to two inputs:

* a normalized central analytic jet for the meromorphic Hasse–Weil
  representative, with the analytic representative `L'` used for all
  derivative statements;
* the Kato–Kolyvagin/Nekovář realization of the Mordell–Weil Kummer
  lattice as a finite-kernel homomorphism into the central-derivative
  lattice `Fin q → ℤ`.
-/

namespace BSD.Verified.Attempt_BSD_W0134_A00134

/-- Reduction of the Kummer lattice bound to the normalized central jet
and the Kato–Kolyvagin derivative-lattice realization. -/
theorem kato_kolyvagin_kummer_lattice_bound_of_central_jet
    (h_jet :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 →
        meromorphicOrderAt L 1 ≠ 1 →
        ∃ (q : ℕ) (L' : ℂ → ℂ),
          2 ≤ q ∧
          Filter.EventuallyEq
            (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L ∧
          AnalyticAt ℂ L' 1 ∧
          meromorphicOrderAt L 1 = (q : WithTop ℤ) ∧
          (∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
          iteratedDeriv q L' 1 ≠ 0)
    (h_kummer :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
        (L L' : ℂ → ℂ) (q : ℕ),
        HasseWeil.HasMeromorphicContinuation E L →
        Filter.EventuallyEq
          (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L →
        AnalyticAt ℂ L' 1 →
        2 ≤ q →
        meromorphicOrderAt L 1 = (q : WithTop ℤ) →
        (∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) →
        iteratedDeriv q L' 1 ≠ 0 →
        Module.Finite ℤ E.Point →
        ∃ Φ : E.Point →+ (Fin q → ℤ), Finite Φ.ker) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 ≠ 0 →
      meromorphicOrderAt L 1 ≠ 1 →
      Module.Finite ℤ E.Point →
      ∃ (n : ℕ) (φ : E.Point →+ (Fin n → ℤ)),
        Finite φ.ker ∧
          ((n : ℤ) : WithTop ℤ) ≤ meromorphicOrderAt L 1 := by
  intro E _ L hL h0 h1 hfin
  obtain ⟨q, L', hq, heq, hAN, hord, hvis, hqne⟩ :=
    h_jet E L hL h0 h1
  obtain ⟨Φ, hΦ⟩ :=
    h_kummer E L L' q hL heq hAN hq hord hvis hqne hfin
  refine ⟨q, Φ, hΦ, ?_⟩
  simpa [hord]

end BSD.Verified.Attempt_BSD_W0134_A00134
