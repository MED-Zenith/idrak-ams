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
/-!
# Finite two-quotient gives doubling representatives

If `A ⧸ B` is finite and `B` is exactly the subgroup of doubles in `A`, then
there is a finite set `S` of representatives such that every `P : A` can be
written as `P = Q + (R + R)` with `Q ∈ S`.  The proof picks one representative
per coset of `B` and uses the doubling hypothesis on the difference.
-/

namespace BSD.Verified.Attempt_BSD_W0052_A00052

theorem finite_two_quotient_gives_doubling_representatives :
    ∀ (A : Type) [AddCommGroup A] (B : AddSubgroup A)
      [Finite (A ⧸ B)],
      (∀ x : A, x ∈ B ↔ ∃ R : A, x = R + R) →
      ∃ S : Finset A, ∀ P : A, ∃ Q ∈ S, ∃ R : A,
        P = Q + (R + R) := by
  intro A _ B hfinite hdouble
  classical
  letI : Fintype (A ⧸ B) := Fintype.ofFinite (A ⧸ B)
  let rep : (A ⧸ B) → A := fun c =>
    Classical.choose (Quotient.exists_rep c)
  have hrep : ∀ c : A ⧸ B, (rep c : A ⧸ B) = c := by
    intro c
    exact Classical.choose_spec (Quotient.exists_rep c)
  let S : Finset A := Finset.univ.image rep
  refine ⟨S, ?_⟩
  intro P
  let c : A ⧸ B := P
  have hmem : P - rep c ∈ B := by
    have h : -rep c + P ∈ B :=
      QuotientAddGroup.eq.mp
        (show (rep c : A ⧸ B) = (P : A ⧸ B) from hrep c)
    simpa [sub_eq_add_neg, add_comm] using h
  obtain ⟨R, hR⟩ := (hdouble (P - rep c)).1 hmem
  refine ⟨rep c, ?_, R, ?_⟩
  · exact Finset.mem_image.mpr ⟨c, Finset.mem_univ c, rfl⟩
  · calc
      P = rep c + (P - rep c) := by abel
      _ = rep c + (R + R) := by rw [hR]

end BSD.Verified.Attempt_BSD_W0052_A00052
