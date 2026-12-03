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
/-!
# Central jets realize independent Mordell–Weil classes

Reduction of the locked node to three independent inputs:

* `Step1` — Mordell–Weil finite generation `Module.Finite ℤ E.Point` (height descent).
* `Step2` — the arithmetic rank bound `q ≤ Module.finrank ℤ E.Point` extracted from
  the normalized central jet data (Euler-system / Selmer content).
* `Step3` — a pure lattice-extraction lemma: a finitely generated `ℤ`-module of
  rank at least `q` contains `q` integrally independent elements.

The reduction itself is pure plumbing: apply the rank bound, then extract points.
-/

namespace BSD.Verified.Attempt_BSD_W0058_A00058

theorem independent_points_of_jet_rank_bound
    (h_mw : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
      Module.Finite ℤ E.Point)
    (h_rank : ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L L' : ℂ → ℂ) (q : ℕ),
      HasseWeil.HasMeromorphicContinuation E L →
      Filter.EventuallyEq
        (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L →
      AnalyticAt ℂ L' 1 → 2 ≤ q →
      ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
        iteratedDeriv q L' 1 ≠ 0) →
      q ≤ Module.finrank ℤ E.Point)
    (h_lattice : ∀ (M : Type) [AddCommGroup M], Module.Finite ℤ M →
      ∀ (q : ℕ), q ≤ Module.finrank ℤ M →
      ∃ P : Fin q → M, LinearIndependent ℤ P) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic]
      (L L' : ℂ → ℂ) (q : ℕ),
      HasseWeil.HasMeromorphicContinuation E L →
      Filter.EventuallyEq
        (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L →
      AnalyticAt ℂ L' 1 → 2 ≤ q →
      ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧
        iteratedDeriv q L' 1 ≠ 0) →
      ∃ P : Fin q → E.Point, LinearIndependent ℤ P := by
  intro E hE L L' q hL hgerm hanalytic hq hjet
  exact h_lattice E.Point (h_mw E) q
    (h_rank E L L' q hL hgerm hanalytic hq hjet)

end BSD.Verified.Attempt_BSD_W0058_A00058
