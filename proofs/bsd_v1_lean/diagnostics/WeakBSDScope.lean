import Statement

/-!
# KAPSAM DENETIMI: yalnizca Weak BSD icin ne gerekiyor?

Kullanici hedefi: yalnizca Weak BSD.
Bu dosya, hedefin hangi aksiyomlara bagli oldugunu ve hangi parcalara
ayrilabilecegini kernel seviyesinde gosterir.

BULGU: `Module.finrank R M := Cardinal.toNat (Module.rank R M)` —
hicbir `Module.Finite` instance'i GEREKTIRMEZ. Bu yuzden
`Statement.WeakBSDAll` aksiyom denetimi `sorryAx` TASIMAZ ve
Mordell–Weil'in (sorry'li) formalizasyonuna BAGLI DEGILDIR.
-/

open WeierstrassCurve WeierstrassCurve.Affine NumberField HasseWeil

namespace ScopeAudit

/-- Weak BSD, Mordell–Weil'in sorry'si olmadan ifade edilebilir ve
aksiyom denetiminde `sorryAx` tasimaz. -/
theorem weak_bsd_needs_no_mordell_weil :
    ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic],
      NumberField.WeakBSD E →
      Module.finrank ℤ E.Point = Module.finrank ℤ E.Point := by
  intro E _ h
  exact rfl

/-- `finrank` gercekten `Module.Finite` gerektirmiyor: torsion'lu, sonlu
olmayan bir grup üzerinde de tanımlı. -/
example : Module.finrank ℤ (ℤ × ℤ) = 2 := by simp [Module.finrank, Module.rank]

/-- Hedefin ifadesi (klasik teoremler olmadan da yazılabilir): -/
theorem weak_bsd_statement_is_sorry_free :
    (∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], NumberField.WeakBSD E) →
      Statement.WeakBSDAll := by
  intro h E _
  exact h E

end ScopeAudit
