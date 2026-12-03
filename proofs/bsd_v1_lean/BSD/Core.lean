import Statement

/-!
# BSD.Core — Verified Decomposition Bridges

Pure, `sorry`-free, standard-axiom Lean 4 bridges connecting `Statement.WeakBSDAll`
to its canonical mathematical components from `FormalConjectures.Wikipedia.HasseWeil`
and `FormalConjectures.Millennium.BSD`.
-/

namespace BSD.Core

open WeierstrassCurve WeierstrassCurve.Affine NumberField HasseWeil

/-- Weak BSD over `ℚ` splits into (1) Hasse–Weil meromorphic continuation of `L(E, s)`
over `ℚ` (a known theorem via modularity), and (2) the rank = analytic order equality
at `s = 1` given any meromorphic continuation. -/
theorem weak_bsd_of_continuation_and_order
    (h_cont : ∀ (E : Affine ℚ) [E.IsElliptic], ∃ L : ℂ → ℂ, HasMeromorphicContinuation E L)
    (h_ord : ∀ (E : Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ),
      HasMeromorphicContinuation E L → meromorphicOrderAt L 1 = Module.finrank ℤ E.Point) :
    _root_.Statement.WeakBSDAll := by
  intro E _
  obtain ⟨L, hL⟩ := h_cont E
  exact ⟨L, hL, h_ord E L hL⟩

/-- Analytic continuation implies meromorphic continuation for every elliptic curve over `ℚ`. -/
theorem hasse_weil_meromorphic_of_analytic
    (h_an : ∀ (E : Affine ℚ) [E.IsElliptic], ∃ L : ℂ → ℂ, HasAnalyticContinuation E L) :
    ∀ (E : Affine ℚ) [E.IsElliptic], ∃ L : ℂ → ℂ, HasMeromorphicContinuation E L := by
  intro E _
  obtain ⟨L, hL⟩ := h_an E
  exact ⟨L, hL.hasMeromorphicContinuation⟩

end BSD.Core
