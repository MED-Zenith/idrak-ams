import Mathlib
import FormalConjectures.Millennium.BSD

/-!
# Teşhis: BSD Proof-DAG motorunun verimlilik denetimi

Bu modül, `idrak` BSD Proof-DAG motorunun **matematiksel ilerleme ölçüsünü**
denetlemek için yazılmıştır. İki kanıt içerir:

## Bulgu 1 — Mathlib yeterliydi; motor gereksiz yere ısıtıyor

DAG düğümü `ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP` ("sonlu meromorfik
mertebe, delikte analitik Taylor normal formuna sahiptir") Mathlib'de
`Mathlib/Analysis/Meromorphic/Order.lean:97`de `meromorphicOrderAt_eq_int_iff`
olarak **hazır**. Motor bu düğümü 8 denemede, ~461k token harcayarak yeniden
keşfetmeye çalıştı. Aşağıdaki kanıt tek satırda uygulama yapmaktadır.

## Bulgu 2 — "İmkânsız" sanılan alt hedefler aritmetiktir

DAG düğümü `SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER_STEP1_STEPB` ("WithTop ℤ
üzerinde mertebe aritmetiği üçlü ayrımı") ifadesinde ne eliptik eğri ne de
L-fonksiyonu geçer; `meromorphicOrderAt`'ın tanımı üzerinden kapanır.

Bu iki bulgu, motorun **kanıt üretmediği** değil, **kanıtlamaya çalıştığı şeyin
yanlış şey** olduğunu gösterir: DAG, gerçek matematiksel engellerden (Hasse–Weil
meromorfik süreklilik, Mordell–Weil sonlu üretim, Kolyvagin/Heegner rank ≤ 1)
uzaklaşıp, yerlerine Mathlib'de zaten bulunan ya da tamamen aritmetik olan alt
hedefler koyuyor.
-/

open scoped Topology
open WeierstrassCurve WeierstrassCurve.Affine NumberField HasseWeil

namespace Diagnostics

/-- **Bulgu 1 — Mathlib yeterliydi.**
Düğüm `ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP` için gereken "sonlu
meromorfik mertebe → delikte analitik Taylor normal formu" sonucu,
`meromorphicOrderAt_eq_int_iff` lemma'sının **doğrudan uygulamasıdır**;
motorun 8 denemesine (~461k token) karşılık 1 satır. -/
theorem finite_order_normal_form_direct
    (L : ℂ → ℂ) (hM : Meromorphic L) (r : ℤ)
    (hord : meromorphicOrderAt L 1 = r) :
    ∃ g : ℂ → ℂ, AnalyticAt ℂ g 1 ∧ g 1 ≠ 0 ∧
      ∀ᶠ z in 𝓝[≠] (1 : ℂ), L z = (z - 1) ^ r • g z := by
  obtain ⟨g, hg_an, hg_ne, hg_eq⟩ :=
    (meromorphicOrderAt_eq_int_iff (hM.meromorphicAt (x := 1))).1 hord
  exact ⟨g, hg_an, hg_ne, hg_eq⟩

/-- **Bulgu 2 — "İmkânsız" sanılan alt hedefler aritmetiktir.**
Düğüm `SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER_STEP1_STEPB` ("WithTop ℤ
üzerinde mertebe aritmetiği üçlü ayrımı"): ifade ne bir eliptik eğri ne de
bir L-fonksiyonu içerir; `meromorphicOrderAt`'ın tanımı üzerinden çözümleme ve
`Int` aritmetiğiyle kapanır. -/
theorem order_arith_trichotomy
    (L : ℂ → ℂ)
    (hne_top : meromorphicOrderAt L 1 ≠ (⊤ : WithTop ℤ))
    (hne_zero : meromorphicOrderAt L 1 ≠ 0)
    (hne_one : meromorphicOrderAt L 1 ≠ 1) :
    meromorphicOrderAt L 1 < 0 ∨
      ∃ r : ℕ, 2 ≤ r ∧ meromorphicOrderAt L 1 = (r : WithTop ℤ) := by
  obtain ⟨n, hn⟩ : ∃ n : ℤ, meromorphicOrderAt L 1 = (n : WithTop ℤ) := by
    cases hx : meromorphicOrderAt L 1 with
    | top => exact absurd hx hne_top
    | coe n => exact ⟨n, rfl⟩
  have hn0 : n ≠ 0 := by
    intro h
    rw [hn, h] at hne_zero
    exact (hne_zero rfl).elim
  have hn1 : n ≠ 1 := by
    intro h
    rw [hn, h] at hne_one
    exact (hne_one rfl).elim
  by_cases hneg : n < 0
  · left
    rw [hn]
    exact (WithTop.coe_lt_coe).2 hneg
  · right
    have h0 : (0 : ℤ) ≤ n := le_of_not_gt hneg
    have hn2 : (2 : ℤ) ≤ n := by omega
    obtain ⟨r, hr⟩ : ∃ r : ℕ, (r : ℤ) = n :=
      ⟨n.toNat, Int.toNat_of_nonneg h0⟩
    have hr2 : (2 : ℤ) ≤ (r : ℤ) := hr ▸ hn2
    refine ⟨r, by exact_mod_cast hr2, ?_⟩
    rw [hn]
    exact congrArg (fun z : ℤ => (z : WithTop ℤ)) hr.symm

end Diagnostics
