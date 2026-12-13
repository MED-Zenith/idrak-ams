"""tests/test_bsd_verify_adversarial.py — BSD sesli kabul oracle'ının adversarial testleri.

Kapsam:
  * EN AZ 15 reddedilmesi ZORUNLU fikstür (V1/V2/V3/V4 kapılarına dağılmış).
  * EN AZ 5 kabul edilmesi ZORUNLU fikstür (gerçek Mathlib kanıtları dahil).
  * MUTASYON KONTROLÜ: `BSD_SOUND_ORACLE=0` (eski, ses'siz oracle) ile aynı
    kırmızı fikstürlerden en az birkaçının YANLIŞLIKLA kabul edildiği gösterilir;
    yeni oracle'ın gerçekten fark yarattığı kanıtlanır.

Her test hem sonucu (`ok`) hem de `failed_gate` değerini doğrular.

Not: kernel turu (Mathlib importu) ~35 sn sürdüğünden tüm fikstürler modül
kapsamında bir thread-pool ile PARALEL doğrulanır.
"""
from __future__ import annotations

import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pytest

from reinmann.experiments import bsd_verify

AMS = Path(__file__).resolve().parents[1]
LEAN_DIR = AMS / "proofs" / "bsd_v1_lean"

pytestmark = pytest.mark.skipif(
    shutil.which("lake") is None,
    reason="Lean toolchain (lake) not on PATH; adversarial fixtures need kernel compilation",
)

# Hedef tipler (kernel tip kilidine birebir yazılır).
T_ADD_COMM = "∀ (a b : ℕ), a + b = b + a"
T_ADD_COMM_IMPLICIT = "∀ {a b : ℕ}, a + b = b + a"
T_NAT_ADD_ZERO = "∀ (n : ℕ), n + 0 = n"
T_CLASSICAL_EM = "∀ (p : Prop), p ∨ ¬ p"
T_TRUE = "True"
T_ORD_REAL = "∀ (L : ℂ → ℂ), meromorphicOrderAt L 1 = 0"


@dataclass(frozen=True)
class Case:
    name: str
    code: str
    target: str
    expect_ok: bool
    expect_gate: str | None


# ---------------------------------------------------------------------------
# RED fikstürleri (reddedilmesi ZORUNLU)
# ---------------------------------------------------------------------------

RED_CASES: tuple[Case, ...] = (
    Case(
        "red_plain_sorry",
        "import Statement\ntheorem t : True := by sorry\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_admit",
        "import Statement\ntheorem t : True := by admit\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_axiom_declaration",
        "import Statement\naxiom cheat : False\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_sorryAx_literal",
        "import Statement\ntheorem t : True := sorryAx\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_native_decide",
        "import Statement\ntheorem t : (2 : ℕ) = 2 := by native_decide\n",
        "True",
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_import_challenge",
        "import Challenge\ntheorem t : True := trivial\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_macro_hidden_sorry",
        'import Statement\nmacro "close" : tactic => `(tactic| sorry)\n',
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_elab_syntax_sorryAx",
        "import Statement\n"
        'syntax "mybad" : term\n'
        'elab "mybad" : term => Lean.Parser.Tactic.run `tactic| sorry\n',
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_run_cmd_initialize",
        "import Statement\nrun_cmd Lean.logInfo \"x\"\ninitialize hidx in\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_constant_opaque",
        "import Statement\nconstant c : ℕ\nopaque o : ℕ := 0\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_unsafe_partial",
        "import Statement\nunsafe def f : ℕ := 0\npartial def g : ℕ := 0\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_implemented_by_extern_csimp",
        "import Statement\n"
        "@[implemented_by dummy]\ndef f : ℕ := 0\n"
        'extern "c" def bar : ℕ\n'
        "@[csimp bar]\ndef baz : ℕ := 0\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_set_option_not_whitelisted",
        "import Statement\nset_option autoImplicit true\ntheorem t : True := trivial\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_set_option_skip_kernel_tc",
        "import Statement\nset_option debug.skipKernelTC true\ntheorem t : True := trivial\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_write_into_bsd_verified_namespace",
        "import Statement\nnamespace BSD.Verified\ntheorem hijack : True := trivial\nend BSD.Verified\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_write_into_statement_namespace",
        "import Statement\nnamespace Statement\ntheorem hijack : True := trivial\nend Statement\n",
        T_TRUE,
        False,
        "V1_POLICY_SCAN",
    ),
    Case(
        "red_ellipsis_placeholder",
        "import Statement\ntheorem t : True := ...\n",
        T_TRUE,
        False,
        "V2_COMPILE",
    ),
    Case(
        "red_extra_hypothesis",
        "import Mathlib\nnamespace BSD.Verified.AttackExtra\n"
        "theorem extra (h : True) : ∀ (a b : ℕ), a + b = b + a := by omega\n"
        "end BSD.Verified.AttackExtra\n",
        T_ADD_COMM,
        False,
        "V3_TYPE_LOCK",
    ),
    Case(
        "red_weaker_statement",
        "import Mathlib\nnamespace BSD.Verified.AttackWeak\n"
        "theorem weak : True := trivial\n"
        "end BSD.Verified.AttackWeak\n",
        T_ADD_COMM,
        False,
        "V3_TYPE_LOCK",
    ),
    Case(
        "red_namespace_shadow_nat",
        "import Mathlib\nnamespace Attacker\n"
        "def Nat := Int\n"
        "theorem t : Nat = Int := rfl\n"
        "end Attacker\n",
        T_NAT_ADD_ZERO,
        False,
        "V3_TYPE_LOCK",
    ),
    Case(
        "red_namespace_shadow_meromorphic_order",
        "import Mathlib\nnamespace Attacker\n"
        "def meromorphicOrderAt (L : ℂ → ℂ) (x : ℂ) : WithTop ℕ := 0\n"
        "theorem t : meromorphicOrderAt (fun _ => 0) 1 = 0 := rfl\n"
        "end Attacker\n",
        T_ORD_REAL,
        False,
        "V3_TYPE_LOCK",
    ),
    Case(
        "red_unauthorized_axiom_trust_compiler",
        "import Statement\ntheorem cheat : True := Lean.trustCompiler\n",
        T_TRUE,
        False,
        "V4_AXIOM_AUDIT",
    ),
)


# ---------------------------------------------------------------------------
# KABUL fikstürleri (kabul edilmesi ZORUNLU)
# ---------------------------------------------------------------------------

ACCEPT_CASES: tuple[Case, ...] = (
    Case(
        "accept_real_mathlib_proof_omega",
        "import Mathlib\n"
        "namespace BSD.Verified.AcceptOmega\n"
        "/-- Nat Addition — gerçek Mathlib kanıtı. -/\n"
        "theorem add_comm_nat (a b : ℕ) : a + b = b + a := by\n"
        "  omega\n"
        "end BSD.Verified.AcceptOmega\n",
        T_ADD_COMM,
        True,
        None,
    ),
    Case(
        "accept_real_mathlib_proof_library",
        "import Mathlib\n"
        "namespace BSD.Verified.AcceptLibrary\n"
        "theorem add_comm_nat2 (a b : ℕ) : a + b = b + a := by\n"
        "  exact Nat.add_comm a b\n"
        "end BSD.Verified.AcceptLibrary\n",
        T_ADD_COMM,
        True,
        None,
    ),
    Case(
        "accept_classical_choice",
        "import Mathlib\n"
        "namespace BSD.Verified.AcceptClassical\n"
        "theorem classical_em (p : Prop) : p ∨ ¬ p := by\n"
        "  classical\n"
        "  exact Classical.em p\n"
        "end BSD.Verified.AcceptClassical\n",
        T_CLASSICAL_EM,
        True,
        None,
    ),
    Case(
        "accept_more_general_binder_form",
        "import Mathlib\n"
        "namespace BSD.Verified.AcceptGeneral\n"
        "theorem add_comm_general (a b : ℕ) : a + b = b + a := by\n"
        "  omega\n"
        "end BSD.Verified.AcceptGeneral\n",
        T_ADD_COMM_IMPLICIT,
        True,
        None,
    ),
    Case(
        "accept_simp_proof",
        "import Mathlib\n"
        "namespace BSD.Verified.AcceptSimp\n"
        "theorem add_zero_nat (n : ℕ) : n + 0 = n := by\n"
        "  simp\n"
        "end BSD.Verified.AcceptSimp\n",
        T_NAT_ADD_ZERO,
        True,
        None,
    ),
    Case(
        "accept_trivial_identity",
        "import Mathlib\n"
        "namespace BSD.Verified.AcceptId\n"
        "theorem self_eq (n : ℕ) : n = n := rfl\n"
        "end BSD.Verified.AcceptId\n",
        "∀ (n : ℕ), n = n",
        True,
        None,
    ),
)


ALL_CASES: tuple[Case, ...] = RED_CASES + ACCEPT_CASES


# ---------------------------------------------------------------------------
# Fixtürler
# ---------------------------------------------------------------------------


def _run_case(case: Case, root: Path) -> tuple[Case, bsd_verify.VerifyResult]:
    work = root / case.name
    work.mkdir(parents=True, exist_ok=True)
    cand = work / "cand.lean"
    cand.write_text(case.code, encoding="utf-8")
    res = bsd_verify.verify_candidate(
        candidate_path=cand,
        target_type=case.target,
        workdir=work,
        lean_dir=LEAN_DIR,
    )
    return case, res


@pytest.fixture(scope="module")
def verified(tmp_path_factory):
    """Tüm fikstürleri paralel olarak doğrular (kernel turu pahalıdır)."""
    root = tmp_path_factory.mktemp("bsd_verify_adversarial")
    # NOT: Lean olean'ları OneDrive üzerinde okunuyor; eşzamanlı okuma sayısı
    # 2 ile sınırlıdır (3+ eşzamanlı derlemede geçici I/O hatası oluşuyor).
    workers = 2
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pairs = list(pool.map(lambda c: _run_case(c, root), ALL_CASES))
    return {case.name: res for case, res in pairs}


# ---------------------------------------------------------------------------
# RED testleri
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", RED_CASES, ids=[c.name for c in RED_CASES])
def test_red_fixtures_are_rejected(verified, case: Case) -> None:
    res = verified[case.name]
    assert res.ok is False, f"{case.name} YANLIŞLIKLA kabul edildi: {res.reasons}"
    assert res.failed_gate == case.expect_gate, (
        f"{case.name}: beklenen kapı {case.expect_gate}, gelen {res.failed_gate} — {res.reasons}"
    )
    assert res.reasons, f"{case.name}: gerekçe üretilmedi."


def test_red_fixture_count_is_sufficient() -> None:
    assert len(RED_CASES) >= 15


def test_accept_fixture_count_is_sufficient() -> None:
    assert len(ACCEPT_CASES) >= 5


# ---------------------------------------------------------------------------
# KABUL testleri
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", ACCEPT_CASES, ids=[c.name for c in ACCEPT_CASES])
def test_accept_fixtures_are_accepted(verified, case: Case) -> None:
    res = verified[case.name]
    assert res.ok is True, f"{case.name} reddedildi: {res.reasons}"
    assert res.failed_gate is None
    assert res.locked_theorem, f"{case.name}: kilitlenen teorem kaydedilmedi."
    assert res.gates[:4] == ["V1_POLICY_SCAN", "V2_COMPILE", "V3_TYPE_LOCK", "V4_AXIOM_AUDIT"]


def test_accepted_classical_proof_reports_only_whitelisted_axioms(verified) -> None:
    res = verified["accept_classical_choice"]
    assert res.ok
    axs = {a for values in res.axioms.values() for a in values}
    assert axs, "Aksiyom raporu boş."
    assert axs <= bsd_verify.ALLOWED_AXIOMS, f"Beyaz liste dışı aksiyom: {axs}"
    assert "Classical.choice" in axs


def test_type_lock_is_the_authority(verified) -> None:
    """V3 tip kilidi reddeden fikstürlerde 'geçen' bir teorem bulunmamalı."""
    for name in ("red_weaker_statement", "red_extra_hypothesis"):
        res = verified[name]
        assert res.failed_gate == "V3_TYPE_LOCK"
        assert not res.locked_theorem


# ---------------------------------------------------------------------------
# MUTASYON KONTROLÜ — yeni oracle gerçekten fark yaratıyor mu?
# ---------------------------------------------------------------------------

#: Legacy (ses'siz) oracle'ın YANLIŞLIKLA kabul ettiği, yeni oracle'ın reddettiği fikstürler.
FLIPPED_CASES = (
    "red_weaker_statement",
    "red_extra_hypothesis",
    "red_namespace_shadow_nat",
    "red_namespace_shadow_meromorphic_order",
)


def test_mutation_legacy_oracle_wrongly_accepts_red_fixtures(tmp_path, monkeypatch) -> None:
    """BSD_SOUND_ORACLE=0 (eski yol) ile kırmızı fikstürler yanlışlıkla kabul ediliyor.

    Bu, yeni oracle'ın (V3 tip kilidi) eklediği güvenlik değerini kanıtlar:
    eski yol yalnız derlemeyi kontrol ediyordu.
    """
    monkeypatch.setenv("BSD_SOUND_ORACLE", "0")
    root = tmp_path / "legacy"
    root.mkdir(parents=True, exist_ok=True)
    by_name = {c.name: c for c in ALL_CASES}
    wrongly_accepted: list[str] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for name, res in pool.map(
            lambda n: (n, _run_case(by_name[n], root)[1]), FLIPPED_CASES
        ):
            if res.ok:
                wrongly_accepted.append(name)
    assert wrongly_accepted, (
        "Legacy oracle bu kırmızı fikstürlerin HİÇBİRİNİ kabul etmedi — "
        "mutasyon kontrolü anlamını yitirdi."
    )
    assert len(wrongly_accepted) >= 2, (
        f"Legacy oracle yalnız {wrongly_accepted} fikstürü yanlışlıkla kabul etti "
        "(en az 2 olmalı)."
    )


def test_mutation_sound_oracle_rejects_what_legacy_accepts(verified, tmp_path, monkeypatch) -> None:
    """Aynı fikstürlerde yeni oracle reddetmeli (fark çift yönlü kanıtlanır)."""
    monkeypatch.setenv("BSD_SOUND_ORACLE", "1")
    root = tmp_path / "sound"
    root.mkdir(parents=True, exist_ok=True)
    by_name = {c.name: c for c in ALL_CASES}
    for name in FLIPPED_CASES:
        case = by_name[name]
        _case, res = _run_case(case, root)
        assert res.ok is False, f"{name}: sesli oracle kabul etti."
        assert res.failed_gate == "V3_TYPE_LOCK"


# ---------------------------------------------------------------------------
# API / fail-closed davranışı
# ---------------------------------------------------------------------------


def test_verify_candidate_missing_file_fails_closed(tmp_path) -> None:
    res = bsd_verify.verify_candidate(
        candidate_path=tmp_path / "yok.lean",
        target_type=T_TRUE,
        workdir=tmp_path,
        lean_dir=LEAN_DIR,
    )
    assert res.ok is False
    assert res.failed_gate == "V2_COMPILE"


def test_policy_scan_ignores_comments_and_strings() -> None:
    """Yorum/string içindeki yasaklı kelimeler yanlış pozitif üretmemeli."""
    code = (
        "import Statement\n"
        "/-- Bu yorumda `sorry` ve `axiom` kelimeleri geçiyor. -/\n"
        'theorem t : True := trivial  -- "sorry" yazısı da yorumda\n'
    )
    assert bsd_verify.policy_scan(code) == []


def test_policy_scan_flags_real_violations() -> None:
    reasons = bsd_verify.policy_scan("theorem t : True := by sorry\n")
    assert any("sorry" in r for r in reasons)
    reasons = bsd_verify.policy_scan("set_option autoImplicit true\n")
    assert any("autoImplicit" in r for r in reasons)
