import Mathlib
import FormalConjectures.Millennium.BSD

/-!
# BSD v1 — Immutable Challenge Specification

The target of this project is the Birch and Swinnerton-Dyer conjecture over ℚ,
a Clay Millennium Prize Problem.

**Statement integrity rule:** the conjecture's definitions (`NumberField.WeakBSD`,
`NumberField.StrongBSD`, `bsdQuotient`) are *imported*, not redefined — they come from
the canonical formalization in `google-deepmind/formal-conjectures`
(`FormalConjectures/Millennium/BSD.lean`), which itself builds on Michael Stoll's
Mordell–Weil formalization. This mirrors the RH precedent: the proven theorem was
Mathlib's own `RiemannHypothesis`, not a project-local restatement.

Only Mathlib + formal_conjectures are imported here. NOTHING imports `Challenge.lean`.
-/

namespace Statement

open WeierstrassCurve WeierstrassCurve.Affine NumberField

/-- **The (strong) Birch and Swinnerton-Dyer conjecture over ℚ** — the Clay Millennium
Prize target, quantified over every elliptic curve over ℚ. -/
def StrongBSDAll : Prop := ∀ (E : Affine ℚ) [E.IsElliptic], NumberField.StrongBSD E

/-- The **weak** Birch and Swinnerton-Dyer conjecture over ℚ (order statement only). -/
def WeakBSDAll : Prop := ∀ (E : Affine ℚ) [E.IsElliptic], NumberField.WeakBSD E

end Statement
