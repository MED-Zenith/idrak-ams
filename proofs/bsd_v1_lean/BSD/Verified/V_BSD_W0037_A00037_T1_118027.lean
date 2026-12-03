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
/-!
# Independent-family lower bound for finrank

A linearly independent finite family in a finitely generated `ℤ`-module bounds
the module’s finrank from below.  The conclusion is transported to `WithTop ℤ`
for use in the higher-order weak-BSD reduction.
-/

namespace BSD.Verified.Attempt_BSD_W0037_A00037

theorem finrank_lower_bound_of_linearIndependent :
    ∀ (M : Type) [AddCommGroup M], Module.Finite ℤ M →
      ∀ (r : ℕ) (P : Fin r → M), LinearIndependent ℤ P →
        (r : WithTop ℤ) ≤ (Module.finrank ℤ M : WithTop ℤ) := by
  intro M _ hM r P hP
  haveI : Module.Finite ℤ M := hM
  have hcard : Fintype.card (Fin r) ≤ Module.finrank ℤ M :=
    hP.fintype_card_le_finrank
  have h : r ≤ Module.finrank ℤ M := by
    simpa using hcard
  have hz : (r : ℤ) ≤ (Module.finrank ℤ M : ℤ) := by
    exact_mod_cast h
  have hz' : ((r : ℤ) : WithTop ℤ) ≤ ((Module.finrank ℤ M : ℤ) : WithTop ℤ) :=
    WithTop.coe_le_coe.mpr hz
  simpa using hz'

end BSD.Verified.Attempt_BSD_W0037_A00037
