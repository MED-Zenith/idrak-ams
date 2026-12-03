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
namespace BSD.Verified.Attempt_BSD_W0018_A00018

/-- A rank-zero abelian group is pointwise torsion: a non-torsion point would
give a linearly independent singleton and hence positive integral rank. -/
theorem rank_zero_pointwise_torsion :
    ∀ (M : Type) [AddCommGroup M], Module.rank ℤ M = 0 →
      ∀ P : M, ∃ n : ℤ, n ≠ 0 ∧ n • P = 0 := by
  intro M _ h_rank P
  by_contra hP
  push_neg at hP
  have h_ind : LinearIndependent ℤ (fun _ : Fin 1 => P) := by
    rw [Fintype.linearIndependent_iff]
    intro g hg i
    have hg0 : g 0 • P = 0 := by
      simpa using hg
    have hi : i = 0 := Subsingleton.elim i 0
    subst i
    by_contra hgi
    exact hP (g 0) hgi hg0
  have h_card : (1 : Cardinal) ≤ Module.rank ℤ M := by
    have h_le := h_ind.cardinal_le_rank
    simpa using h_le
  have h_pos : 0 < Module.rank ℤ M :=
    lt_of_lt_of_le zero_lt_one h_card
  simp [h_rank] at h_pos

end BSD.Verified.Attempt_BSD_W0018_A00018
