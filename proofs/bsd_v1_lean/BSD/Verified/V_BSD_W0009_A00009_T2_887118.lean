import Statement
import BSD.Core
import BSD.Verified.V_KimiW2_WeakBSD_Split_827740
import BSD.Verified.V_KimiW3_OrderZero_1185
import BSD.Verified.V_BSD_W0007_A00007_T1_507667
import BSD.Verified.V_BSD_W0008_A00008_T1_95124
namespace BSD.Verified.Attempt_BSD_W0009_A00009

/-- The Kolyvagin nonvanishing rank bound, Mordell–Weil finite generation,
and the local analytic interpretation of order zero combine to prove
finiteness of the Mordell–Weil group in analytic rank zero. -/
theorem kolyvagin_rank_zero_finiteness_of_nonvanishing
    (h_kolyvagin_rank_zero :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
        HasseWeil.HasMeromorphicContinuation E L →
        L 1 ≠ 0 →
        Module.finrank ℤ E.Point = 0)
    (h_mordell_weil :
      ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
        Module.Finite ℤ E.Point)
    (h_order_zero_ne :
      ∀ (L : ℂ → ℂ), Meromorphic L →
        meromorphicOrderAt L 1 = 0 → L 1 ≠ 0)
    (h_fg_finrank_zero_finite :
      ∀ (M : Type) [AddCommGroup M],
        Module.Finite ℤ M → Module.finrank ℤ M = 0 → Finite M) :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasseWeil.HasMeromorphicContinuation E L →
      meromorphicOrderAt L 1 = 0 →
      Finite E.Point := by
  intro E _ L hL hOrder
  apply h_fg_finrank_zero_finite E.Point (h_mordell_weil E)
  exact h_kolyvagin_rank_zero E L hL
    (h_order_zero_ne L hL.1 hOrder)

end BSD.Verified.Attempt_BSD_W0009_A00009
