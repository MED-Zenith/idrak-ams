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
/-!
# Finite additive groups are pointwise torsion

For an element `P` of a finite additive commutative group, its additive order is
a nonzero natural number. Coercing this order to `ℤ` gives the required nonzero
integer annihilator of `P`.
-/

namespace BSD.Verified.Attempt_BSD_W0032_A00032

/-- Every element of a finite additive commutative group is annihilated by a
nonzero integer. -/
theorem finite_addCommGroup_pointwise_torsion :
    ∀ (M : Type) [AddCommGroup M], Finite M → ∀ P : M,
      ∃ n : ℤ, n ≠ 0 ∧ n • P = 0 := by
  intro M _ hM P
  letI : Finite M := hM
  classical
  letI : Fintype M := Fintype.ofFinite M
  have hpos : 0 < addOrderOf P := addOrderOf_pos P
  refine ⟨(addOrderOf P : ℤ), ?_, ?_⟩
  · exact_mod_cast hpos.ne'
  · simpa using (addOrderOf_nsmul_eq_zero P)

end BSD.Verified.Attempt_BSD_W0032_A00032
