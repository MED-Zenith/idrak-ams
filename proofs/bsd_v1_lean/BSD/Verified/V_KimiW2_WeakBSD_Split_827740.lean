import Statement
import BSD.Core
namespace BSD.Verified.Attempt_BSD_W0002_A00002

/-- Weak BSD given continuation reduces to the two classical low-order cases and,
beyond those cases, the two opposite algebraic/analytic rank comparisons. -/
theorem weak_bsd_given_continuation_of_rank_comparisons
    (h_order_zero :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 0 →
        Module.finrank ℤ E.Point = 0)
    (h_order_one :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 = 1 →
        Module.finrank ℤ E.Point = 1)
    (h_rank_le_order :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 →
        meromorphicOrderAt L 1 ≠ 1 →
        (Module.finrank ℤ E.Point : WithTop ℤ) ≤ meromorphicOrderAt L 1)
    (h_order_le_rank :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        meromorphicOrderAt L 1 ≠ 0 →
        meromorphicOrderAt L 1 ≠ 1 →
        meromorphicOrderAt L 1 ≤ (Module.finrank ℤ E.Point : WithTop ℤ)) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 = Module.finrank ℤ E.Point := by
  intro E _ L hL
  by_cases h0 : meromorphicOrderAt L 1 = 0
  · have hr0 : Module.finrank ℤ E.Point = 0 := h_order_zero E L hL h0
    calc
      meromorphicOrderAt L 1 = 0 := h0
      _ = (Module.finrank ℤ E.Point : WithTop ℤ) := by simp [hr0]
  by_cases h1 : meromorphicOrderAt L 1 = 1
  · have hr1 : Module.finrank ℤ E.Point = 1 := h_order_one E L hL h1
    calc
      meromorphicOrderAt L 1 = 1 := h1
      _ = (Module.finrank ℤ E.Point : WithTop ℤ) := by simp [hr1]
  · exact le_antisymm
      (h_order_le_rank E L hL h0 h1)
      (h_rank_le_order E L hL h0 h1)

end BSD.Verified.Attempt_BSD_W0002_A00002
