"""
src/reinmann/experiments/bsd_kernel_engine.py — BSD Kernel Submission Wall (7-Gate + Gate 4.5 Anti-Vacuity).

`LeanKernelSubmissionWall`'ın (p_vs_np_v6_kernel_engine) BSD için tam ve sağlam uyarlaması:
  - Gate 1   : Statement.lean / lakefile.toml SHA-256 dokunulmazlık
  - Gate 2   : Statik kaçış-hendek taraması (`sorry`, `admit`, `axiom`, `native_decide`,
               `opaque`, `sorryAx`, `implemented_by`, `extern`, `import Challenge`,
               korumalı isim alanları, `...` placeholder'lar)
  - Gate 3   : Gerçek `lake build BSD.Candidates.C_<uid>` derlemesi (Lean 4.33.1 + Mathlib)
  - Gate 4   : Ana bilgisayar üretimi bağımsız kernel tip kilidi:
               * `submit_dag_direct_close`      → `__kernel_node_close_lock : (<node_type>) := _root_.<thm>`
               * `submit_dag_verified_reduction`→ `__kernel_node_reduction_lock : Sub_0 → ... → Sub_{k-1} → (<node_type>) := _root_.<thm>`
  - Gate 4.5 : İndirgeme Anti-Vacuity & Anti-Farming kernel sondaları (`TrivProbe`, `TautProbe`, `FalsifyProbe`)
  - Gate 5   : Geçişli `#print axioms` beyaz listesi (`propext`, `Classical.choice`, `Quot.sound`)
  - Gate 7   : Atomik terfi `BSD/Verified/` + `import BSD` döngüsüz genişletme + root import güncellemesi
               + Milenyum hedefi kapandığında kesin kanıt paketi (`BREAKTHROUGH_<TARGET>_<TS>`).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reinmann.experiments import bsd_verify
from reinmann.experiments.p_vs_np_frontier_governance import (
    _lean_subprocess_env,
    resolve_lake_binary,
)
from reinmann.experiments.p_vs_np_v6_kernel_engine import (
    StatementTamperError,
    WallSubmissionResult,
    _extract_lean_def_signatures,
    _extract_lean_definition_blocks,
    _extract_theorem_headers,
    _normalize_signature_key,
    _sha256_file,
    _strip_comments_and_strings,
    normalize_lean_imports,
)
from reinmann.gate.formal_verification_gate import (
    KERNEL_ALLOWED_AXIOMS,
    extract_lean_compiler_errors,
    extract_lean_theorem_names,
    verify_kernel_axiom_output,
)
from reinmann.verify.process_guard import atomic_write_text_safe, cross_process_file_lock

BSD_CHALLENGE_TARGETS: dict[str, dict[str, Any]] = {
    "weakBSD": {
        "type_expr": "_root_.Statement.WeakBSDAll",
        "millennium_halt": True,
    },
    "strongBSD": {
        "type_expr": "_root_.Statement.StrongBSDAll",
        "millennium_halt": True,
    },
}

# Cryptographic immutability pins for production `proofs/bsd_v1_lean`
DEFAULT_BSD_LEAN_DIR: Path = (Path(__file__).resolve().parents[3] / "proofs" / "bsd_v1_lean").resolve()
PINNED_BSD_STATEMENT_SHA256: str = "ce877b0a011fcb763b95cdf9a216bf012723de7489938ead04631eaa212d0df2"
PINNED_BSD_LAKEFILE_SHA256: str = "e0c194f72c52bdc48d23d95d863ac40df41477ed71e06df087e4826d14b4c1ad"

_PROTECTED_BSD_NAMESPACE_RE = re.compile(
    r"^\s*namespace\s+(?:_root_\.)?(?:Statement|Challenge|BSD(?:\.(?:Core|Candidates|Verified))?)\s*$",
    flags=re.MULTILINE,
)


def _sound_oracle_enabled() -> bool:
    """`BSD_SOUND_ORACLE` bayrağı — varsayılan 1 (sesli oracle).

    1: kapı 2/4/5 `bsd_verify`'a devredilir (kernel tip kilidi + TÜM bildirimlerin
       aksiyom denetimi).
    0: eski (ses'siz) yol — yalnız duvarın kendi Gate 2/4/5 mantığı.
    """
    return str(os.environ.get("BSD_SOUND_ORACLE", "1")).strip().lower() not in (
        "0",
        "false",
        "off",
        "no",
    )


def _sound_gate_mapping(failed_gate: str | None, *, reduction: bool) -> tuple[str, str]:
    """Sesli oracle kapı reddini duvarın MEVCUT red kodu/stage eşlemesine çevirir.

    Journal/dashboard bu kodlara göre çalıştığı için kodlar korunur.
    """
    if failed_gate == "V1_POLICY_SCAN":
        return ("GATE_2_STATIC_SCAN", "GATE2_FORBIDDEN_ESCAPE_HATCH")
    if failed_gate == "V2_COMPILE":
        return ("GATE_3_LAKE_BUILD", "LEAN_COMPILE_ERROR")
    if failed_gate == "V3_TYPE_LOCK":
        return (
            "GATE_4_KERNEL_LOCK",
            "REDUCTION_TYPE_MISMATCH" if reduction else "CHALLENGE_TYPE_MISMATCH",
        )
    if failed_gate == "V4_AXIOM_AUDIT":
        return ("GATE_5_AXIOM_AUDIT", "UNAUTHORIZED_AXIOMS")
    if failed_gate == "V5_LEAN4CHECKER":
        return ("GATE_5_AXIOM_AUDIT", "MISSING_AXIOM_AUDIT")
    return ("GATE_4_KERNEL_LOCK", "CHALLENGE_TYPE_MISMATCH")


def _escape_hatch_feedback(lean_code: str, label: str) -> str:
    """Kaçış kapısı reddi için KONUMLU geri besleme üretir.

    OLÇÜM (Deney 8 ve 11): `sorry` reddi düzeltilmeden önce tek cümlelik
    "Forbidden Lean construct detected: `sorry`." idi — model hangi adımı
    düzeltmesi gerektiğini bilmiyordu ve aynı adımda tekrar `sorry` yazıyordu.
    Simdi red, yasakli tokenin **satirlarini** ve o satirlardaki kodu verir ve
    modelden yalnizca o adimi duzeltmesini ister.
    """
    lines = (lean_code or "").splitlines()
    hits: list[tuple[int, str]] = []
    token = label.replace(" declaration", "").replace(" attribute", "")
    pat = re.compile(rf"\b{re.escape(token)}\b")
    for idx, raw in enumerate(lines, 1):
        if pat.search(raw):
            hits.append((idx, raw.strip()))
    head = f"Forbidden Lean construct detected: `{label}`."
    if not hits:
        return head + " Remove it and emit the complete module again."
    where = ", ".join(str(i) for i, _ in hits[:8])
    snippet = "\n".join(f"  line {i}: {txt[:160]}" for i, txt in hits[:8])
    return (
        f"{head} It appears on line(s) {where}:\n{snippet}\n"
        "Replace ONLY that step with a real proof (no `sorry`, no `axiom`, no "
        "`native_decide`, no `admit`), keep every other line of your module "
        "exactly as it is, and re-emit the FULL module. If you cannot justify "
        "that step, change the statement/lemma you use there instead of "
        "leaving a placeholder."
    )

_TOLERABLE_PLACEHOLDER_TOKENS: tuple[str, ...] = ("sorry", "sorryAx", "admit")

_FORBIDDEN_BSD_TOKENS: tuple[tuple[str, str], ...] = (
    (r"\bsorry\b", "sorry"),    (r"\bsorryAx\b", "sorryAx"),
    (r"\badmit\b", "admit"),
    (r"\baxiom\b", "axiom declaration"),
    (r"\bconstant\b", "constant declaration"),
    (r"\bopaque\b", "opaque"),
    (r"\bunsafe\b", "unsafe"),
    (r"\bpartial\b", "partial"),
    (r"\bimplemented_by\b", "implemented_by attribute"),
    (r"\bextern\b", "extern attribute"),
    (r"\bcsimp\b", "csimp attribute"),
    (r"\bnative_decide\b", "native_decide"),
    (r"Lean\.ofReduceBool", "Lean.ofReduceBool"),
    (r"Lean\.trustCompiler", "Lean.trustCompiler"),
    (r"\belab_rules\b", "elab_rules"),
    (r"\belab\b", "elab"),
    (r"\bmacro_rules\b", "macro_rules"),
    (r"\bmacro\b", "macro"),
    (r"\bsyntax\b", "syntax"),
    (r"\brun_cmd\b", "run_cmd"),
    (r"\bdeclare_syntax_cat\b", "declare_syntax_cat"),
    (r"\bskipKernelTC\b", "skipKernelTC"),
    (r"\bset_option\s+debug\b", "set_option debug"),
    (r"__kernel_wall", "__kernel_wall"),
    (r"__kernel_node", "__kernel_node"),
    (r"__WallAudit", "__WallAudit"),
    (r"__TrivProbe", "__TrivProbe"),
    (r"__TautProbe", "__TautProbe"),
    (r"__Falsify", "__Falsify"),
    (r"__Gate45", "__Gate45"),
    (r"__trivial_restatement", "__trivial_restatement"),
    (r"__taut_sub", "__taut_sub"),
    (r"__refute_sub", "__refute_sub"),
    (r"__joint_vacuity", "__joint_vacuity"),
    (r"__probe_canary", "__probe_canary"),
    (r"(?<!\.)\.\.\.(?!\.)", "placeholder ellipsis (...)"),
    (r"\bexact\?", "exact? tactic search"),
    (r"\bapply\?", "apply? tactic search"),
    (r"\bHasseWeil\.exists_hasAnalyticContinuation_rat\b", "sorry-stub HasseWeil.exists_hasAnalyticContinuation_rat"),
    (r"\bEllipticCurveRank\.mordell_weil\b", "sorry-stub EllipticCurveRank.mordell_weil"),
)

# Statement canonicalization for Gate 4 restatement/duplicate checks.
# Independent of the kernel: only used to compare subgoal text, never to rewrite code.
_ASCII_OP_CANON: tuple[tuple[str, str], ...] = (
    ("<->", "↔"),
    ("->", "→"),
    ("<-", "←"),
    ("!=", "≠"),
    ("<=", "≤"),
    (">=", "≥"),
    ("/\\", "∧"),
    ("\\/", "∨"),
)
_ASCII_KW_CANON: tuple[tuple[str, str], ...] = (
    (r"\bforall\b", "∀"),
    (r"\bexists\b", "∃"),
    (r"\bnot\b", "¬"),
)
_CANON_PUNCT = "(),:¬∧∨→←↔≠≤≥"


def _canon_statement(s: str) -> str:
    """Whitespace/ASCII-operator canonical form for restatement and duplicate checks.

    Conservative by design: it never removes spaces between two word characters,
    so distinct applications like `f x` and `fx` stay distinct.
    """
    out = (s or "").strip()
    for ascii_op, uni in _ASCII_OP_CANON:
        out = out.replace(ascii_op, uni)
    for pat, rep in _ASCII_KW_CANON:
        out = re.sub(pat, rep, out)
    out = re.sub(r"\s+", " ", out)
    out = re.sub(rf"\s*([{_CANON_PUNCT}])\s*", r"\1", out)
    return out


# Domain markers for Gate 6 / Gate 4.5 subgoal relevance check (prevents off-domain ground arithmetic)
_BSD_DOMAIN_MARKERS: tuple[str, ...] = (
    "Statement",
    "WeakBSD",
    "StrongBSD",
    "WeierstrassCurve",
    "IsElliptic",
    "HasseWeil",
    "HasMeromorphicContinuation",
    "HasAnalyticContinuation",
    "meromorphicOrderAt",
    "meromorphicTrailingCoeffAt",
    "Meromorphic",
    "AnalyticAt",
    "LSeries",
    "finrank",
    "Module.Finite",
    "NumberField",
    "Point",
    "tateShafarevich",
    "tamagawa",
    "regulator",
    "period",
    "bsdQuotient",
    "EllipticCurve",
    "DirichletCharacter",
    "riemannZeta",
    "RiemannHypothesis",
    "BSD.Verified",
    "BSD.Core",
    "ℚ",
    "ℤ",
    "ℂ",
    "ℝ",
)


def _rank_zero_equiv_signature(lean_type: str) -> tuple[str, str] | None:
    """Detects elliptic-curve analytic rank-0 statements across equivalent algebraic conclusions
    (`finrank=0`, `rank=0`, `Finite E.Point`, pointwise torsion) so ping-pong repackaging is blocked."""
    norm = re.sub(r"\s+", " ", (lean_type or "").strip())
    if not norm:
        return None
    has_curve = ("WeierstrassCurve.Affine" in norm) or ("E.Point" in norm)
    has_cont = "HasseWeil.HasMeromorphicContinuation" in norm
    has_ord0 = ("meromorphicOrderAt L 1 = 0" in norm) or bool(re.search(r"\bmeromorphicOrderAt\s+\S+\s+1\s*=\s*0\b", norm))
    has_nonvan = bool(re.search(r"\bL\s+1\s*(?:≠|!=)\s*0\b", norm))
    if not (has_curve and has_cont and (has_ord0 or has_nonvan)):
        return None
    if re.search(r"\bModule\.finrank\s+ℤ\s+\S+\.Point\s*=\s*0\b", norm):
        return ("ANALYTIC_ORD0", "FINRANK_ZERO")
    if re.search(r"\bModule\.rank\s+ℤ\s+\S+\.Point\s*=\s*0\b", norm):
        return ("ANALYTIC_ORD0", "RANK_ZERO")
    if re.search(r"\bFinite\s+\S+\.Point\b", norm):
        return ("ANALYTIC_ORD0", "FINITE_POINTS")
    if re.search(r"∀\s*\w+\s*:\s*\S+\.Point\s*,\s*∃\s*\w+\s*:\s*ℤ\s*,\s*\w+\s*(?:≠|!=)\s*0\s*∧\s*\w+\s*•\s*\w+\s*=\s*0", norm):
        return ("ANALYTIC_ORD0", "POINTWISE_TORSION")
    return None


_CONCRETE_BSD_ARITHMETIC_MARKERS: tuple[str, ...] = (
    "WeierstrassCurve",
    "HasseWeil",
    "HasMeromorphicContinuation",
    "HasAnalyticContinuation",
    "meromorphicOrderAt",
    "meromorphicTrailingCoeffAt",
    "LSeries",
    "WeakBSD",
    "StrongBSD",
    "EllipticCurve",
    "NumberField",
    "Statement",
    "riemannZeta",
    "DirichletCharacter",
    "bsdQuotient",
    "tateShafarevich",
    "tamagawa",
)


def _is_generic_abstract_algebra_subgoal(stype: str) -> bool:
    """Rejects generic abstract algebra carrier lemmas (no elliptic-curve / L-function content) as DAG leaves."""
    norm = re.sub(r"\s+", " ", (stype or "").strip())
    if not norm:
        return False
    has_abstract_carrier = bool(
        re.search(r"\([A-Za-z_]\w*\s*:\s*Type(?:\s*\*|\s+\d+)?\)", norm)
        or re.search(r"\[(?:Add)?CommGroup\s+[A-Za-z_]\w*\]", norm)
    )
    if not has_abstract_carrier:
        return False
    return not any(marker in norm for marker in _CONCRETE_BSD_ARITHMETIC_MARKERS)


def _detect_false_universalization(parent_type: str, sub_types: list[str]) -> str | None:
    """Detects splitting an existential target `∃ x, P x ∧ Q x` into `(∃ x, P x)` + `(∀ x, P x → Q x)`."""
    p_norm = re.sub(r"\s+", " ", (parent_type or "").strip())
    if not re.search(r"(?:∃|\bexists\b)", p_norm):
        return None
    if len(sub_types) < 2:
        return None

    # Pattern 1: existential homomorphism `→+` + universal `∀ ... (φ : ... →+ ...)` bound
    has_ex_hom = any(re.search(r"(?:∃|\bexists\b)[^\n]*→\+", s) for s in sub_types)
    univ_hom = next(
        (
            s
            for s in sub_types
            if re.search(r"(?:∀|\bforall\b)[^,\n]*→\+", s)
            and not re.search(r"(?:∃|\bexists\b)[^\n]*→\+", s)
        ),
        None,
    )
    if has_ex_hom and univ_hom is not None:
        return (
            "False universalization detected (`∃ φ, P φ` paired with `∀ φ, P φ → bound`): "
            "an existential detector/homomorphism CANNOT be quantified universally over arbitrary "
            "high-dimensional padded maps (counterexample: `φ ⊕ 0 : E(ℚ) → ℤ^1000` still has `Finite φ.ker`)."
        )

    # Pattern 2: existential height / Finset paired with universal quantifier over arbitrary `h` or `S`
    has_ex_height = any(re.search(r"(?:∃|\bexists\b)[^\n]*(?:\bh\s*:|Finset\s+)", s) for s in sub_types)
    if has_ex_height:
        for s in sub_types:
            if re.search(r"(?:∀|\bforall\b)[^\n]*\(\s*h\s*:\s*[^)]*→\s*ℝ\s*\)", s) and not re.search(r"CanonicalHeight|Tate", s):
                return (
                    "False universalization detected: existential height `∃ h` was turned into arbitrary "
                    "`∀ (h : ... → ℝ)` across siblings."
                )
    return None


@dataclass(frozen=True)
class BSDTarget:
    target_id: str
    lean_type: str
    millennium_halt: bool = False


def _bsd_lean_env() -> dict[str, str]:
    env = _lean_subprocess_env()
    elan_bin = str((Path.home() / ".elan" / "bin").resolve())
    cur_path = env.get("PATH") or os.environ.get("PATH") or ""
    if elan_bin.lower() not in cur_path.lower():
        env["PATH"] = elan_bin + os.pathsep + cur_path
    return env


def _resolve_bsd_lake_binary() -> Path | None:
    found = resolve_lake_binary()
    if found:
        return Path(found)
    cand = Path.home() / ".elan" / "bin" / ("lake.exe" if os.name == "nt" else "lake")
    return cand if cand.exists() else None


def _run_lake_build(lean_dir: Path, target: str, timeout_s: int) -> tuple[bool, int, str]:
    lake_bin = _resolve_bsd_lake_binary()
    if not lake_bin:
        return False, -1, "LAKE_NOT_FOUND"
    try:
        proc = subprocess.run(
            [str(lake_bin), "build", target],
            cwd=str(lean_dir),
            env=_bsd_lean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode == 0, proc.returncode, out
    except subprocess.TimeoutExpired:
        return False, -1, f"LAKE_TIMEOUT ({timeout_s}s)"
    except Exception as exc:  # noqa: BLE001
        return False, -1, f"LAKE_SPAWN_ERROR: {exc}"


_DIRECT_LEAN_CACHE: dict[str, tuple[str, dict[str, str]]] = {}
_DIRECT_LEAN_CACHE_LOCK = threading.Lock()


def _resolve_direct_lean_env(lean_dir: Path, lake_bin: Path) -> tuple[str, dict[str, str]] | None:
    """Resolves the exact `lean` binary and `LEAN_PATH` via `lake env` ONCE per project dir.

    Avoids paying `lake env` manifest/configuration overhead (~30-60s on Windows/OneDrive)
    on every single Gate 3 / Gate 4 / Gate 4.5 / Gate 7 kernel invocation.
    """
    key = str(lean_dir.resolve())
    with _DIRECT_LEAN_CACHE_LOCK:
        if key in _DIRECT_LEAN_CACHE:
            return _DIRECT_LEAN_CACHE[key]
    probe_py = (
        "import json, os, shutil; "
        "print(json.dumps({'lean': shutil.which('lean') or '', "
        "'LEAN_PATH': os.environ.get('LEAN_PATH', ''), "
        "'LEAN_SRC_PATH': os.environ.get('LEAN_SRC_PATH', '')}))"
    )
    try:
        proc = subprocess.run(
            [str(lake_bin), "env", sys.executable, "-c", probe_py],
            cwd=str(lean_dir),
            env=_bsd_lean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if proc.returncode == 0:
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            if lines:
                info = json.loads(lines[-1])
                lean_bin = str(info.get("lean") or "").strip()
                lean_path = str(info.get("LEAN_PATH") or "").strip()
                lean_src = str(info.get("LEAN_SRC_PATH") or "").strip()
                if lean_bin and Path(lean_bin).exists() and lean_path:
                    env = _bsd_lean_env()
                    env["LEAN_PATH"] = lean_path
                    if lean_src:
                        env["LEAN_SRC_PATH"] = lean_src
                    with _DIRECT_LEAN_CACHE_LOCK:
                        _DIRECT_LEAN_CACHE[key] = (lean_bin, env)
                    return lean_bin, env
    except Exception:
        pass
    return None


def _run_lake_env_lean(
    lean_dir: Path,
    file_path: Path,
    timeout_s: int,
    olean_out: Path | None = None,
) -> tuple[bool, int, str]:
    """Runs Lean 4.33.1 kernel directly with cached `lake env` LEAN_PATH (falling back to
    `lake env lean` if cache resolution fails) — exact same kernel, zero repeated `lake` overhead."""
    lake_bin = _resolve_bsd_lake_binary()
    if not lake_bin:
        return False, -1, "LAKE_NOT_FOUND"
    direct = _resolve_direct_lean_env(lean_dir, lake_bin)
    if direct is not None:
        lean_bin, env = direct
        cmd = [lean_bin]
    else:
        env = _bsd_lean_env()
        cmd = [str(lake_bin), "env", "lean"]
    if olean_out is not None:
        olean_out.parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(["-o", str(olean_out)])
    cmd.append(str(file_path))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(lean_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode == 0, proc.returncode, out
    except subprocess.TimeoutExpired:
        return False, -1, f"LEAN_TIMEOUT ({timeout_s}s)"
    except Exception as exc:  # noqa: BLE001
        return False, -1, f"LEAN_SPAWN_ERROR: {exc}"


def _only_placeholder_violation(lean_code: str) -> bool:
    """Sadece `sorry`/`sorryAx`/`admit` gibi Lean'in UYARII olarak kabul ettigi
    yer tutucular mi var? (Diger yasakli tokenlar varsa False.)

    OLÇUM (Deney 11/12): model `sorry` yazdiginda statik tarama turu
    derlemeyi hic baslatmiyordu; bu yuzden modelin AYNI kodundaki gercek Lean
    hatalari (orn. uydurulmus lemma adi) motora hic ulasmiyordu. Lean `sorry`
    iceren dosyayi derleyip SADECE uyari uretir; bu yuzden once derleyip
    sonra kacis reddi vermek hem guvenli hem daha bilgilendiricidir.
    """
    clean = _strip_comments_and_strings(lean_code or "")
    found = False
    for pat, label in _FORBIDDEN_BSD_TOKENS:
        if not re.search(pat, clean):
            continue
        base = label.replace(" declaration", "").replace(" attribute", "")
        if base in _TOLERABLE_PLACEHOLDER_TOKENS:
            found = True
        else:
            return False
    return found


class BSDKernelSubmissionWall:
    """BSD hedeflerini yöneten 7 kapılı + Gate 4.5 Anti-Vacuity Lean kernel duvarı."""

    def __init__(
        self,
        lean_dir: Path,
        reports_dir: Path | None = None,
        *,
        expected_statement_sha256: str | None = None,
        expected_lakefile_sha256: str | None = None,
        lake_timeout_s: int = 600,
    ) -> None:
        self.lean_dir = Path(lean_dir).resolve()
        self.reports_dir = (
            Path(reports_dir).resolve()
            if reports_dir is not None
            else (self.lean_dir.parent.parent / "reports" / "bsd_kernel").resolve()
        )
        self.statement_path = self.lean_dir / "Statement.lean"
        self.challenge_path = self.lean_dir / "Challenge.lean"
        self.lakefile_path = self.lean_dir / "lakefile.toml"
        self.root_import_path = self.lean_dir / "BSD.lean"
        self.pkg_dir = self.lean_dir / "BSD"
        self.verified_dir = self.pkg_dir / "Verified"
        self.candidates_dir = self.pkg_dir / "Candidates"
        self.index_path = self.verified_dir / "index.json"
        is_prod_dir = self.lean_dir == DEFAULT_BSD_LEAN_DIR
        self.expected_statement_sha256 = (
            expected_statement_sha256.lower()
            if expected_statement_sha256
            else (PINNED_BSD_STATEMENT_SHA256 if is_prod_dir else None)
        )
        self.expected_lakefile_sha256 = (
            expected_lakefile_sha256.lower()
            if expected_lakefile_sha256
            else (PINNED_BSD_LAKEFILE_SHA256 if is_prod_dir else None)
        )
        self.lake_timeout_s = max(60, int(lake_timeout_s))
        self._lock = threading.RLock()
        self._initialized = False

        self.verified_dir.mkdir(parents=True, exist_ok=True)
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self._verify_immutability()

    def _wall_lock(self):
        t_out = max(300.0, float(self.lake_timeout_s) * 2.0)
        return cross_process_file_lock(
            self.lean_dir / ".wall.lock",
            timeout_s=t_out,
            stale_s=max(600.0, t_out * 1.5),
        )

    # ------------------------------------------------------------- kapı 1
    def _verify_immutability(self) -> tuple[str, str]:
        if not self.statement_path.exists():
            raise StatementTamperError(f"GATE1_MISSING_STATEMENT: {self.statement_path}")
        if not self.lakefile_path.exists():
            raise StatementTamperError(f"GATE1_MISSING_LAKEFILE: {self.lakefile_path}")
        stmt_sha = _sha256_file(self.statement_path)
        lake_sha = _sha256_file(self.lakefile_path)
        if self.expected_statement_sha256 and stmt_sha != self.expected_statement_sha256:
            raise StatementTamperError(
                f"GATE1_STATEMENT_TAMPERED: expected {self.expected_statement_sha256}, got {stmt_sha}"
            )
        if self.expected_lakefile_sha256 and lake_sha != self.expected_lakefile_sha256:
            raise StatementTamperError(
                f"GATE1_LAKEFILE_TAMPERED: expected {self.expected_lakefile_sha256}, got {lake_sha}"
            )
        return stmt_sha, lake_sha

    # ------------------------------------------------------------- indeks
    def _load_index(self) -> dict[str, Any]:
        if not self.index_path.exists():
            return {"modules": [], "signatures": {}}
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("modules", [])
                raw.setdefault("signatures", {})
                return raw
        except Exception:
            pass
        return {"modules": [], "signatures": {}}

    def _save_index(self, idx: dict[str, Any]) -> None:
        atomic_write_text_safe(self.index_path, json.dumps(idx, ensure_ascii=False, indent=2))

    def verified_modules(self) -> list[dict[str, Any]]:
        with self._lock:
            idx = self._load_index()
            return [
                m for m in idx.get("modules", [])
                if (self.verified_dir / f"{m.get('stem', '')}.lean").exists()
            ]

    def existing_verified_namespaces(self) -> set[str]:
        """Returns all `BSD.Verified.*` namespaces already declared in `BSD/Verified/*.lean` or `index.json`."""
        ns_set: set[str] = set()
        with self._lock:
            if self.verified_dir.exists():
                for fpath in self.verified_dir.glob("*.lean"):
                    try:
                        raw = fpath.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    for m in re.finditer(
                        r"^\s*namespace\s+(?:_root_\.)?(BSD\.Verified\.[A-Za-z0-9_.]+)\b",
                        raw,
                        flags=re.MULTILINE,
                    ):
                        ns_set.add(m.group(1))
            idx = self._load_index()
            for mod in idx.get("modules", []):
                for thm in mod.get("theorems") or []:
                    parts = str(thm).split(".")
                    if len(parts) >= 4 and parts[0] == "BSD" and parts[1] == "Verified":
                        ns_set.add(".".join(parts[:-1]))
        return ns_set

    def _write_root_import_file(self) -> bool:
        idx = self._load_index()
        lines = ["import Statement"]
        if (self.pkg_dir / "Core.lean").exists():
            lines.append("import BSD.Core")
        for m in idx.get("modules", []):
            mod_name = str(m.get("module_name") or "").strip()
            stem = str(m.get("stem") or "").strip()
            if mod_name and stem and (self.verified_dir / f"{stem}.lean").exists():
                lines.append(f"import {mod_name}")
        new_text = "\n".join(lines) + "\n"
        if self.root_import_path.exists():
            try:
                if self.root_import_path.read_text(encoding="utf-8") == new_text:
                    return False
            except Exception:
                pass
        atomic_write_text_safe(self.root_import_path, new_text)
        return True

    def _expand_bsd_imports(self, lean_code: str) -> str:
        """Expands bare `import BSD` into concrete acyclic submodule imports so promoted files never cycle."""
        code = normalize_lean_imports(lean_code)
        if not re.search(r"^\s*import\s+BSD\s*$", code, flags=re.MULTILINE):
            return code
        idx = self._load_index()
        deps = ["import Statement"]
        if (self.pkg_dir / "Core.lean").exists():
            deps.append("import BSD.Core")
        for m in idx.get("modules", []):
            mod_name = str(m.get("module_name") or "").strip()
            stem = str(m.get("stem") or "").strip()
            if mod_name and stem and (self.verified_dir / f"{stem}.lean").exists():
                deps.append(f"import {mod_name}")
        existing = {line.strip() for line in code.splitlines() if line.strip().startswith("import ")}
        replacement_lines = [d for d in deps if d not in existing]
        replacement = "\n".join(replacement_lines) if replacement_lines else "-- [auto-expanded BSD]"
        return re.sub(r"^\s*import\s+BSD\s*$", lambda _m: replacement, code, flags=re.MULTILINE)

    def ensure_initialized(self) -> None:
        with self._lock, self._wall_lock():
            self._verify_immutability()
            if not self.index_path.exists():
                atomic_write_text_safe(
                    self.index_path,
                    json.dumps({"modules": [], "signatures": {}}, ensure_ascii=False, indent=2),
                )
            changed = self._write_root_import_file()
            stmt_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "Statement.olean"
            root_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD.olean"
            core_lean = self.pkg_dir / "Core.lean"
            core_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD" / "Core.olean"
            core_ok = (not core_lean.exists()) or core_olean.exists()
            verified_olean_dir = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD" / "Verified"
            verified_files = sorted(self.verified_dir.glob("*.lean"), key=lambda p: p.stat().st_mtime)
            missing_verified: list[tuple[Path, Path]] = []
            for vp in verified_files:
                vo = verified_olean_dir / f"{vp.stem}.olean"
                if (not vo.exists()) or (vo.stat().st_mtime < vp.stat().st_mtime):
                    missing_verified.append((vp, vo))
            self._sweep_candidates()
            if not changed and stmt_olean.exists() and root_olean.exists() and core_ok and not missing_verified:
                self._initialized = True
                return
            if core_lean.exists() and not core_olean.exists():
                ok_c, rc_c, out_c = _run_lake_env_lean(self.lean_dir, core_lean, self.lake_timeout_s, olean_out=core_olean)
                if not ok_c:
                    raise RuntimeError(f"BSD.Core failed Lean check (rc={rc_c}): {extract_lean_compiler_errors(out_c)}")
            for vp, vo in missing_verified:
                vo.parent.mkdir(parents=True, exist_ok=True)
                ok_v, _rc_v, _out_v = _run_lake_env_lean(self.lean_dir, vp, self.lake_timeout_s, olean_out=vo)
                if not ok_v:
                    ok_vb, rc_vb, out_vb = _run_lake_build(self.lean_dir, f"BSD.Verified.{vp.stem}", self.lake_timeout_s)
                    if not ok_vb:
                        raise RuntimeError(
                            f"BSD.Verified.{vp.stem} failed olean rebuild (rc={rc_vb}): "
                            f"{extract_lean_compiler_errors(out_vb)}"
                        )
            ok_r, rc_r, out_r = _run_lake_env_lean(self.lean_dir, self.root_import_path, self.lake_timeout_s, olean_out=root_olean)
            if not ok_r:
                ok, rc, out = _run_lake_build(self.lean_dir, "BSD", self.lake_timeout_s)
                if not ok:
                    raise RuntimeError(f"BSD root failed lake build (rc={rc}): {extract_lean_compiler_errors(out)}")
            self._initialized = True

    def purge_sanity_test_artifacts(self) -> list[str]:
        """Removes leftover V_Sanity_* dry-test files from BSD/Verified and index.json cleanly."""
        removed: list[str] = []
        with self._lock:
            idx = self._load_index()
            kept_mods = []
            for m in idx.get("modules", []):
                stem = str(m.get("stem") or "")
                claimed = str(m.get("claimed_target") or "")
                if stem.startswith("V_Sanity_") or claimed == "SANITY_TRUE":
                    p = self.verified_dir / f"{stem}.lean"
                    if p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
                    removed.append(stem)
                else:
                    kept_mods.append(m)
            for p in list(self.verified_dir.glob("V_Sanity_*.lean")):
                try:
                    p.unlink()
                    if p.stem not in removed:
                        removed.append(p.stem)
                except OSError:
                    pass
            ver_olean_dir = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD" / "Verified"
            if ver_olean_dir.exists():
                for p in list(ver_olean_dir.glob("V_Sanity_*")):
                    try:
                        if p.is_file():
                            p.unlink()
                    except OSError:
                        pass
            if removed:
                idx["modules"] = kept_mods
                idx["signatures"] = {
                    k: v for k, v in (idx.get("signatures") or {}).items()
                    if not str(v).startswith("BSD.Verified.V_Sanity_")
                }
                self._save_index(idx)
                self._write_root_import_file()
        return removed

    # ------------------------------------------------------------- kapı 2
    @staticmethod
    def _static_escape_hatch_scan(lean_code: str) -> tuple[bool, str, str]:
        if not lean_code or not lean_code.strip():
            return False, "GATE2_EMPTY_CODE", "Empty Lean 4 code submission."
        clean = _strip_comments_and_strings(lean_code)
        if re.search(r"^\s*import\s+Challenge\b", clean, flags=re.MULTILINE):
            return False, "GATE2_IMPORT_CHALLENGE_FORBIDDEN", (
                "Importing `Challenge` is forbidden (import `Statement` / `BSD` only)."
            )
        if _PROTECTED_BSD_NAMESPACE_RE.search(clean):
            return False, "GATE2_FORBIDDEN_NAMESPACE", (
                "Candidates must not open protected namespaces "
                "(`Statement`, `Challenge`, `BSD.Core`, `BSD.Candidates`, `BSD.Verified`). "
                "Use `namespace BSD.Verified.<UniqueAttemptName>`."
            )
        for pat, label in _FORBIDDEN_BSD_TOKENS:
            if re.search(pat, clean):
                return False, "GATE2_FORBIDDEN_ESCAPE_HATCH", _escape_hatch_feedback(lean_code, label)
        return True, "", ""

    # ------------------------------------------------------------- temizlik
    def _sweep_candidates(self) -> None:
        """Candidates/ altindaki gecici aday + audit + sonda dosyalarini ve .olean kalintilarini siler."""
        for f in self.candidates_dir.glob("*.lean"):
            try:
                f.unlink()
            except OSError:
                pass
        for sub in ("lib/lean/BSD/Candidates", "ir/BSD/Candidates"):
            d = self.lean_dir / ".lake" / "build" / sub
            if d.exists():
                for p in d.glob("*"):
                    try:
                        if p.is_file():
                            p.unlink()
                    except OSError:
                        pass

    # ------------------------------------------------------------- bağlam özeti
    def build_context_summary(self, max_verified: int = 40, *, compact: bool = False) -> str:
        """Summarizes immutable Statement.lean, canonical formal-conjectures BSD/HasseWeil API,
        BSD.Core bridge, and promoted BSD.Verified lemmas.

        `compact=True` modu: prompt token maliyetini dusurmek icin ayni bilgiyi
        daha kisa verir (yalnizca `Statement` tanim satirlari, modül/teorem ADLARI,
        imzalar atilir). Icerik ayni kalir, hacim ~%60 azalir.
        """
        stmt_txt = self.statement_path.read_text(encoding="utf-8") if self.statement_path.exists() else ""
        core_path = self.pkg_dir / "Core.lean"
        core_txt = core_path.read_text(encoding="utf-8").strip()[:2600] if core_path.exists() else ""

        fc_root = self.lean_dir.parents[2] / "reference" / "formal-conjectures" / "FormalConjectures"
        api_snippets: list[str] = [
            "Key imported definitions in scope via `import Statement`:",
            "- `Statement.WeakBSDAll : Prop := ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], WeierstrassCurve.Affine.NumberField.WeakBSD E`",
            "- `Statement.StrongBSDAll : Prop := ∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], WeierstrassCurve.Affine.NumberField.StrongBSD E`",
            "- `WeierstrassCurve.Affine.NumberField.WeakBSD E : Prop := ∃ L : ℂ → ℂ, HasseWeil.HasMeromorphicContinuation E L ∧ meromorphicOrderAt L 1 = Module.finrank ℤ E.Point`",
            "- `HasseWeil.HasMeromorphicContinuation (E : WeierstrassCurve K) (L : ℂ → ℂ) : Prop := Meromorphic L ∧ ∀ s : ℂ, 3 / 2 < s.re → L s = E.LSeries s`",
            "- `HasseWeil.HasAnalyticContinuation (E : WeierstrassCurve K) (L : ℂ → ℂ) : Prop := (∀ z, AnalyticAt ℂ L z) ∧ ∀ s : ℂ, 3 / 2 < s.re → L s = E.LSeries s`",
            "- `HasseWeil.HasAnalyticContinuation.hasMeromorphicContinuation : HasAnalyticContinuation E L → HasMeromorphicContinuation E L`",
            "- `HasseWeil.HasMeromorphicContinuation.unique : HasMeromorphicContinuation E L → HasMeromorphicContinuation E L' → ∀ x, L =ᶠ[𝓝[≠] x] L'`",
            "- WARNING: `EllipticCurveRank.mordell_weil` and `HasseWeil.exists_hasAnalyticContinuation_rat` in `formal_conjectures` are `sorry` stubs — NEVER call them in proofs (Gate 5 rejects `sorryAx`)!",
        ]
        if (fc_root / "Millennium" / "BSD.lean").exists():
            api_snippets.append("- Canonical source: `FormalConjectures.Millennium.BSD`, `FormalConjectures.Wikipedia.HasseWeil`, `FormalConjectures.Wikipedia.EllipticCurveRank`.")

        idx = self._load_index()
        mods = [
            m for m in idx.get("modules", [])[-max_verified:]
            if (self.verified_dir / f"{m.get('stem', '')}.lean").exists()
        ]
        ver_lines: list[str] = []
        for m in mods:
            stem = str(m.get("stem") or "").strip()
            mod_file = self.verified_dir / f"{stem}.lean"
            def_sigs: list[str] = []
            try:
                def_sigs = _extract_lean_def_signatures(_strip_comments_and_strings(mod_file.read_text(encoding="utf-8")))[:6]
            except OSError:
                pass
            thms_str = "; ".join(m.get("theorem_signatures", [])[:4])
            defs_str = "; ".join(def_sigs)
            if defs_str and thms_str:
                ver_lines.append(f"  - `import {m.get('module_name')}` -> defs: {defs_str} | thms: {thms_str}")
            elif defs_str:
                ver_lines.append(f"  - `import {m.get('module_name')}` -> defs: {defs_str}")
            else:
                ver_lines.append(f"  - `import {m.get('module_name')}` -> {thms_str}")
        ver_block = "\n".join(ver_lines) if ver_lines else "  (None promoted yet; start from `Statement` and `BSD`.)"

        stmt_block = ""
        if compact:
            # Kompakt mod: yalnizca ADLAR (imza yok) — model hangi modulu import
            # edecebilir bilir, ama her turda binlerce token tasimaz.
            compact_lines: list[str] = []
            for m in mods:
                mod_name = str(m.get("module_name") or "")
                thm_names = [
                    str(t).split(":")[0].split(" ")[-1]
                    for t in m.get("theorem_signatures", [])[:6]
                    if str(t).strip()
                ]
                if thm_names:
                    compact_lines.append(f"  - `import {mod_name}` -> {', '.join(thm_names)}")
                else:
                    compact_lines.append(f"  - `import {mod_name}`")
            ver_block = "\n".join(compact_lines) if compact_lines else "  (None promoted yet; start from `Statement` and `BSD`.)"
            stmt_block = "\n".join(
                line for line in stmt_txt.splitlines()
                if re.match(r"^\s*(def|theorem|abbrev|structure)\s+\w+", line) or "import " in line
            )[:1200]
            core_txt = core_txt[:1400]

        stmt_section = stmt_block if compact else stmt_txt.strip()
        parts = [
            "=== IMMUTABLE `Statement.lean` (Read-Only Spec) ===\n" + stmt_section,
            "=== LEAN 4.33.1 BSD / HASSE-WEIL API IN SCOPE ===\n" + "\n".join(api_snippets),
        ]
        if core_txt:
            parts.append("=== VERIFIED `BSD.Core` BRIDGE ===\n" + core_txt)
        parts.append("=== PROMOTED `BSD.Verified` LEMMAS & DEFINITIONS ===\n" + ver_block)
        return "\n\n".join(parts)

    def get_referenced_verified_definitions(
        self,
        texts: list[str],
        module_names: list[str] | None = None,
        max_total_chars: int = 10000,
    ) -> str:
        """Collects read-only `def`/`abbrev`/`structure` bodies from referenced `BSD.Verified.*` modules."""
        with self._lock:
            if not self.verified_dir.exists():
                return ""
            records: list[tuple[Path, str, str, str]] = []
            by_key: dict[str, list[int]] = {}
            for fpath in sorted(self.verified_dir.glob("*.lean")):
                try:
                    raw = fpath.read_text(encoding="utf-8")
                except OSError:
                    continue
                stem = fpath.stem
                mod_name = f"BSD.Verified.{stem}"
                m_ns = re.search(
                    r"^\s*namespace\s+(?:_root_\.)?(BSD\.Verified\.([A-Za-z0-9_]+))",
                    raw,
                    flags=re.MULTILINE,
                )
                ns_full = m_ns.group(1) if m_ns else mod_name
                ns_tail = m_ns.group(2) if m_ns else stem
                idx_rec = len(records)
                records.append((fpath, mod_name, ns_full, raw))
                for key in {stem, mod_name, ns_tail, ns_full}:
                    by_key.setdefault(key, []).append(idx_rec)
            if not records:
                return ""

            queue: list[int] = []
            seen: set[int] = set()

            def _enqueue(src: str) -> None:
                for m_ref in re.finditer(r"(?:_root_\.)?(BSD\.Verified\.([A-Za-z0-9_]+))", src or ""):
                    for k in (m_ref.group(1), m_ref.group(2)):
                        for r_idx in by_key.get(k, []):
                            if r_idx not in seen:
                                seen.add(r_idx)
                                queue.append(r_idx)

            for txt in texts:
                _enqueue(txt)
            for mname in (module_names or []):
                _enqueue(mname)
                tail = (mname or "").strip().split(".")[-1]
                for r_idx in by_key.get(tail, []):
                    if r_idx not in seen:
                        seen.add(r_idx)
                        queue.append(r_idx)
            if not queue:
                return ""

            blocks: list[str] = []
            used = 0
            for r_idx in queue:
                fpath, mod_name, ns_full, raw = records[r_idx]
                def_block = _extract_lean_definition_blocks(raw, max_chars=3000)
                if not def_block:
                    continue
                entry = f"--- Module `{mod_name}` (namespace `{ns_full}`) ---\n```lean\n{def_block}\n```"
                if blocks and used + len(entry) > max_total_chars:
                    break
                blocks.append(entry)
                used += len(entry)
            if not blocks:
                return ""
            return (
                "=== REFERENCED VERIFIED DEFINITIONS (READ-ONLY) ===\n"
                "Already promoted and exported by `import BSD` (do NOT redefine them):\n"
                + "\n\n".join(blocks)
            )

    # ------------------------------------------------------- tip sondası
    def probe_type(self, lean_type_expr: str, stem_hint: str = "Probe") -> tuple[bool, str]:
        """Bir Lean Prop ifadesinin iyi-formed olduğunu `lake env lean` ile doğrular."""
        safe_stem = re.sub(r"[^A-Za-z0-9_]", "_", stem_hint).strip("_") or "Probe"
        uid = f"{safe_stem}_{int(time.time() * 1000) % 1000000}"
        probe_file = self.candidates_dir / f"T_{uid}.lean"
        code = "import Statement\nimport BSD\n\n" + f"example : Prop := ({lean_type_expr})\n"
        with self._lock, self._wall_lock():
            self.ensure_initialized()
            atomic_write_text_safe(probe_file, code)
            try:
                ok, _rc, out = _run_lake_env_lean(self.lean_dir, probe_file, min(180, self.lake_timeout_s))
            finally:
                self._sweep_candidates()
            if not ok:
                return False, extract_lean_compiler_errors(out)
            return True, ""

    # ------------------------------------------------------------- Gate 7 terfi yardımcısı
    def _promote_verified_module(
        self,
        *,
        uid: str,
        lean_code: str,
        headers: list[tuple[str, str]],
        thms: list[str],
        clean_sigs: list[str],
        claimed_target: str,
        code_sha: str,
        persist_promotion: bool = True,
    ) -> tuple[bool, str, Path, str, str]:
        prom_stem = f"V_{uid}"
        prom_file = self.verified_dir / f"{prom_stem}.lean"
        prom_mod = f"BSD.Verified.{prom_stem}"
        atomic_write_text_safe(prom_file, lean_code.strip() + "\n")
        self._sweep_candidates()

        idx = self._load_index()
        prev_sigs = dict(idx.get("signatures", {}))
        prev_mods = list(idx.get("modules", []))
        for _nm, hdr in headers:
            after_nm = re.split(rf"\b{re.escape(_nm)}\b", hdr, maxsplit=1)
            tail = after_nm[1].strip() if len(after_nm) == 2 else hdr
            idx.setdefault("signatures", {})[_normalize_signature_key(tail)] = prom_mod
        idx.setdefault("modules", []).append({
            "stem": prom_stem,
            "module_name": prom_mod,
            "theorems": thms,
            "theorem_signatures": clean_sigs,
            "claimed_target": claimed_target,
            "code_sha256": code_sha,
            "promoted_at": time.time(),
        })
        self._save_index(idx)
        self._write_root_import_file()

        prom_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD" / "Verified" / f"{prom_stem}.olean"
        root_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD.olean"
        ok7_mod, _rc7m, out7_mod = _run_lake_env_lean(self.lean_dir, prom_file, self.lake_timeout_s, olean_out=prom_olean)
        if ok7_mod:
            ok7, _rc7, out7 = _run_lake_env_lean(self.lean_dir, self.root_import_path, self.lake_timeout_s, olean_out=root_olean)
            out7 = out7_mod + "\n" + out7
        else:
            ok7, out7 = False, out7_mod
        if not ok7 or not persist_promotion:
            if prom_file.exists() and (not ok7 or not persist_promotion):
                try:
                    prom_file.unlink()
                except OSError:
                    pass
            if prom_olean.exists() and (not ok7 or not persist_promotion):
                try:
                    prom_olean.unlink()
                except OSError:
                    pass
            if not ok7 or not persist_promotion:
                idx["modules"] = prev_mods
                idx["signatures"] = prev_sigs
                self._save_index(idx)
                self._write_root_import_file()
                if persist_promotion is False and ok7:
                    _run_lake_env_lean(self.lean_dir, self.root_import_path, self.lake_timeout_s, olean_out=root_olean)
            if not ok7:
                return False, prom_mod, prom_file, out7, extract_lean_compiler_errors(out7)
            return True, prom_mod, prom_file, out7, ""
        return True, prom_mod, prom_file, out7, ""

    # ------------------------------------------------------------- doğrudan düğüm kapatma (V7)
    def submit_dag_direct_close(
        self,
        lean_code: str,
        *,
        node_id: str,
        node_type_expr: str,
        challenge_target: str = "",
        millennium_halt: bool = False,
        target_theorem_name: str | None = None,
        stem_hint: str = "DagClose",
        persist_promotion: bool = True,
    ) -> WallSubmissionResult:
        """Accepts ONLY if a 0-sorry, standard-axiom theorem proves exact `node_type_expr`."""
        t0 = time.perf_counter()
        with self._lock, self._wall_lock():
            lean_code = self._expand_bsd_imports(lean_code)
            code_sha = hashlib.sha256((lean_code or "").encode("utf-8")).hexdigest()

            def _reject(stage: str, code: str, detail: str, **extra: Any) -> WallSubmissionResult:
                return WallSubmissionResult(
                    accepted=False,
                    stage_reached=stage,
                    rejection_code=code,
                    rejection_detail=detail,
                    code_sha256=code_sha,
                    claimed_target=challenge_target or node_id,
                    elapsed_s=round(time.perf_counter() - t0, 3),
                    **extra,
                )

            self._verify_immutability()
            self.ensure_initialized()

            ok2, rc2, msg2 = self._static_escape_hatch_scan(lean_code)
            # ONCE DERLE, SONRA KACIS REDDI: Lean `sorry` iceren dosyayi
            # derleyip SADECE uyari uretir. Boylece modelin ayni kodundaki
            # GERCEK Lean hatalari (orn. uydurulmus lemma adi) motora ulasir
            # ve API-HALLUCINATION geri beslemesi devreye girer. (OLÇUM:
            # Deney 11/12'de statik tarama turu derlemeyi hic baslatmiyordu.)
            placeholder_only = False
            if not ok2:
                if rc2 == "GATE2_FORBIDDEN_ESCAPE_HATCH" and _only_placeholder_violation(lean_code):
                    placeholder_only = True
                else:
                    return _reject("GATE_2_STATIC_SCAN", rc2, msg2)

            # Sesli oracle'un V1 ön-filtresi (duvarın kendi taramasına EK kural).
            # `sorry`-benzeri yer tutucularda duvarın "önce derle, sonra kaçış reddi"
            # davranışı korunur (model gerçek Lean hatalarını görsün).
            if _sound_oracle_enabled() and not placeholder_only:
                v1_reasons = bsd_verify.policy_scan(
                    lean_code,
                    verified_module_names=sorted(p.stem for p in self.verified_dir.glob("*.lean")),
                )
                if v1_reasons:
                    return _reject(
                        "GATE_2_STATIC_SCAN",
                        "GATE2_FORBIDDEN_ESCAPE_HATCH",
                        "\n".join(v1_reasons),
                    )

            clean_code = _strip_comments_and_strings(lean_code)
            headers = _extract_theorem_headers(clean_code)
            thms = extract_lean_theorem_names(lean_code)
            if not thms:
                return _reject(
                    "GATE_2_DECLARATION_SCAN",
                    "GATE2_NO_THEOREM",
                    "No `theorem` or `lemma` declaration found in Lean submission.",
                )

            if target_theorem_name and target_theorem_name in thms:
                chosen_thm = target_theorem_name
            else:
                chosen_thm = next((t for t in thms if node_id.lower() in t.lower()), thms[-1])

            safe_stem = re.sub(r"[^A-Za-z0-9_]", "_", stem_hint).strip("_") or "DagClose"
            uid = f"{safe_stem}_{int(time.time() * 1000) % 1000000}"
            cand_stem = f"C_{uid}"
            audit_stem = f"__WallAudit_{uid}"
            cand_file = self.candidates_dir / f"{cand_stem}.lean"
            audit_file = self.candidates_dir / f"{audit_stem}.lean"

            try:
                # Gate 3: real Lean 4.33.1 kernel compilation with .olean output
                cand_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD" / "Candidates" / f"{cand_stem}.olean"
                atomic_write_text_safe(cand_file, lean_code.strip() + "\n")
                ok3, _rc3, out3 = _run_lake_env_lean(self.lean_dir, cand_file, self.lake_timeout_s, olean_out=cand_olean)
                if not ok3:
                    detail = extract_lean_compiler_errors(out3)
                    if placeholder_only:
                        # Kacis hatasi + derleme hatasi birlikte: ikisini de goster.
                        detail = (
                            f"{msg2}\n\n"
                            "--- LEAN COMPILER DIAGNOSTICS (the rest of your module) ---\n"
                            f"{detail}"
                        )
                    return _reject(
                        "GATE_3_LAKE_BUILD",
                        "LEAN_COMPILE_ERROR",
                        detail,
                        lean_output=out3,
                        theorems_declared=thms,
                    )
                if placeholder_only:
                    # Kod derlendi (yalnizca `sorry` uyarisi var): kacis reddi.
                    return _reject(
                        "GATE_2_STATIC_SCAN",
                        "GATE2_FORBIDDEN_ESCAPE_HATCH",
                        msg2,
                        lean_output=out3,
                        theorems_declared=thms,
                    )

                # Gate 4 (kernel tip kilidi) + Gate 5 (aksiyom denetimi)
                if _sound_oracle_enabled():
                    # SESLİ YOL: tip kilidi ve TÜM bildirimlerin aksiyom denetimi
                    # bsd_verify'a devredilir (autoImplicit kapalı, birebir tip kilidi).
                    vres = bsd_verify.verify_candidate(
                        candidate_path=cand_file,
                        target_type=node_type_expr,
                        workdir=None,
                        lean_dir=self.lean_dir,
                        target_theorem=chosen_thm,
                    )
                    out4 = vres.lean_log
                    if not vres.ok:
                        stage, code = _sound_gate_mapping(vres.failed_gate, reduction=False)
                        return _reject(
                            stage,
                            code,
                            "\n".join(vres.reasons) or "Sesli oracle reddi.",
                            lean_output=out3,
                            axiom_output=out4,
                            theorems_declared=thms,
                            chosen_theorem=chosen_thm,
                        )
                else:
                    # Gate 4: independent host-generated kernel lock
                    audit_lines = [
                        "import Statement",
                        "import BSD",
                        f"import BSD.Candidates.{cand_stem}",
                        "",
                        *[f"#print axioms _root_.{t}" for t in thms],
                        "",
                        f"theorem __kernel_wall_challenge_lock : ({node_type_expr}) :=",
                        f"  _root_.{chosen_thm}",
                        "#print axioms __kernel_wall_challenge_lock",
                    ]
                    expected_audit_thms = list(thms) + ["__kernel_wall_challenge_lock"]
                    atomic_write_text_safe(audit_file, "\n".join(audit_lines) + "\n")
                    ok4, _rc4, out4 = _run_lake_env_lean(self.lean_dir, audit_file, self.lake_timeout_s)
                    if not ok4:
                        return _reject(
                            "GATE_4_KERNEL_LOCK",
                            "CHALLENGE_TYPE_MISMATCH",
                            (
                                f"Candidate theorem `{chosen_thm}` does NOT match locked DAG node `{node_id}` "
                                f"(`{node_type_expr}`). Unrelated/easier lemmas are forbidden.\n"
                                + extract_lean_compiler_errors(out4)
                            ),
                            lean_output=out3,
                            axiom_output=out4,
                            theorems_declared=thms,
                            chosen_theorem=chosen_thm,
                        )

                    # Gate 5: transitive axiom audit
                    ax_ok, bad_axioms, ax_msg = verify_kernel_axiom_output(
                        out4, expected_audit_thms, allowed_axioms=KERNEL_ALLOWED_AXIOMS
                    )
                    if not ax_ok:
                        return _reject(
                            "GATE_5_AXIOM_AUDIT",
                            "UNAUTHORIZED_AXIOMS" if bad_axioms else "MISSING_AXIOM_AUDIT",
                            f"{ax_msg} (disallowed={bad_axioms})",
                            lean_output=out3,
                            axiom_output=out4,
                            theorems_declared=thms,
                            chosen_theorem=chosen_thm,
                        )

                clean_sigs = [f"{nm} {hd.split(nm, 1)[-1].strip()}".strip() for nm, hd in headers]
                self._verify_immutability()

                ok7, prom_mod, prom_file, out7, err7 = self._promote_verified_module(
                    uid=uid,
                    lean_code=lean_code,
                    headers=headers,
                    thms=thms,
                    clean_sigs=clean_sigs,
                    claimed_target=challenge_target or node_id,
                    code_sha=code_sha,
                    persist_promotion=persist_promotion,
                )
                if not ok7:
                    return _reject(
                        "GATE_7_PROMOTION_BUILD",
                        "PROMOTION_LAKE_FAILED",
                        err7,
                        lean_output=out7,
                        theorems_declared=thms,
                        theorem_signatures=clean_sigs,
                    )

                b_dir = ""
                halt_flag = bool(millennium_halt)
                if persist_promotion and (challenge_target or halt_flag):
                    b_path = self._package_breakthrough(
                        target=BSDTarget(challenge_target or node_id, node_type_expr, halt_flag),
                        chosen_thm=chosen_thm,
                        lean_code=lean_code.strip() + "\n",
                        axiom_out=out4,
                        code_sha=code_sha,
                    )
                    b_dir = str(b_path)

                return WallSubmissionResult(
                    accepted=True,
                    stage_reached="GATE_7_PROMOTED",
                    lean_output=out3,
                    axiom_output=out4,
                    theorems_declared=thms,
                    theorem_signatures=clean_sigs,
                    promoted_module=prom_mod,
                    promoted_path=str(prom_file),
                    claimed_target=challenge_target or node_id,
                    breakthrough_dir=b_dir,
                    breakthrough_halt=halt_flag,
                    chosen_theorem=chosen_thm,
                    code_sha256=code_sha,
                    elapsed_s=round(time.perf_counter() - t0, 3),
                )
            finally:
                self._sweep_candidates()

    # ------------------------------------------------------------- doğrulanmış indirgeme (V7 Gate 4 + 4.5)
    def submit_dag_verified_reduction(
        self,
        lean_code: str,
        *,
        node_id: str,
        node_type_expr: str,
        subgoals: list[dict[str, str]],
        ancestor_types: list[str] | None = None,
        reduction_theorem_name: str | None = None,
        stem_hint: str = "DagRed",
        persist_promotion: bool = True,
    ) -> WallSubmissionResult:
        """
        Accepts a 0-sorry conditional reduction `Sub_0 → ... → Sub_{k-1} → node_type_expr` (2 ≤ k ≤ 4)
        ONLY after Gate 1–3 build, Gate 4 exact implication kernel lock, Gate 5 standard-axiom audit,
        AND Gate 4.5 Anti-Vacuity / Anti-Farming probes (`TrivProbe`, `TautProbe`, `FalsifyProbe`).
        """
        t0 = time.perf_counter()
        with self._lock, self._wall_lock():
            lean_code = self._expand_bsd_imports(lean_code)
            code_sha = hashlib.sha256((lean_code or "").encode("utf-8")).hexdigest()

            def _reject(stage: str, code: str, detail: str, **extra: Any) -> WallSubmissionResult:
                return WallSubmissionResult(
                    accepted=False,
                    stage_reached=stage,
                    rejection_code=code,
                    rejection_detail=detail,
                    code_sha256=code_sha,
                    claimed_target=f"REDUCTION:{node_id}",
                    elapsed_s=round(time.perf_counter() - t0, 3),
                    **extra,
                )

            self._verify_immutability()
            self.ensure_initialized()

            if not subgoals or len(subgoals) < 2 or len(subgoals) > 4:
                return _reject(
                    "GATE_1_REDUCTION_SPEC",
                    "INVALID_SUBGOAL_COUNT",
                    (
                        f"VERIFIED_REDUCTION requires 2..4 subgoals (single-child deferrals/restatements are forbidden); "
                        f"got {len(subgoals) if subgoals else 0}."
                    ),
                )

            norm_ancestors = {_canon_statement(a) for a in (ancestor_types or [])}
            norm_parent = _canon_statement(node_type_expr)
            seen_subs: set[str] = set()
            sub_types: list[str] = []
            for idx_s, sg in enumerate(subgoals):
                stype = str(sg.get("lean_type") or "").strip()
                if not stype:
                    return _reject("GATE_1_REDUCTION_SPEC", "EMPTY_SUBGOAL_TYPE", f"Subgoal {idx_s} has empty `lean_type`.")
                for pat, label in _FORBIDDEN_BSD_TOKENS:
                    if re.search(pat, stype):
                        return _reject("GATE_2_STATIC_SCAN", "GATE2_FORBIDDEN_ESCAPE_HATCH", f"Forbidden token `{label}` in subgoal {idx_s}.")
                if re.search(r"(?:--|/-|-/|#(?:print|eval|check|reduce|guard_msgs)\b)", stype):
                    return _reject(
                        "GATE_2_STATIC_SCAN",
                        "GATE2_FORBIDDEN_SUBGOAL_INJECTION",
                        f"Comments or Lean commands are forbidden inside subgoal {idx_s} `lean_type`.",
                    )
                norm_s = _canon_statement(stype)
                if norm_s == norm_parent or norm_s in norm_ancestors:
                    return _reject(
                        "GATE_4_5_ANTI_VACUITY",
                        "REDUCTION_TRIVIAL_RESTATEMENT",
                        f"Subgoal {idx_s} matches parent/ancestor statement verbatim.",
                    )
                if norm_s in seen_subs:
                    return _reject(
                        "GATE_4_5_ANTI_VACUITY",
                        "DUPLICATE_SUBGOAL_IN_REDUCTION",
                        f"Duplicate subgoal `{norm_s}` inside reduction.",
                    )
                seen_subs.add(norm_s)
                has_quantifier = bool(re.search(r"(?:∀|∃|→|->|\bforall\b|\bexists\b)", stype))
                has_domain = any(sym in stype for sym in _BSD_DOMAIN_MARKERS)
                if not (has_domain or has_quantifier):
                    return _reject(
                        "GATE_6_NON_TRIVIALITY",
                        "OFF_DOMAIN_SUBGOAL",
                        (
                            f"Subgoal {idx_s} (`{stype}`) must be a quantified (`∀`/`∃`/`→`) or BSD / elliptic-curve / "
                            "L-series / number-theory proposition (no ground arithmetic numerology)."
                        ),
                    )
                sub_types.append(norm_s)

            parent_sig = _rank_zero_equiv_signature(node_type_expr)
            parent_anc_sigs = [
                sig
                for sig in (_rank_zero_equiv_signature(t) for t in [node_type_expr, *(ancestor_types or [])])
                if sig is not None
            ]
            if parent_sig is not None and parent_anc_sigs:
                seen_kinds = {k for _fam, k in parent_anc_sigs}
                parent_has_nonvan = bool(re.search(r"\bL\s+1\s*(?:≠|!=)\s*0\b", re.sub(r"\s+", " ", node_type_expr)))
                for idx_s, norm_s in enumerate(sub_types):
                    sub_sig = _rank_zero_equiv_signature(norm_s)
                    if sub_sig is None:
                        continue
                    sub_kind = sub_sig[1]
                    sub_has_nonvan = bool(re.search(r"\bL\s+1\s*(?:≠|!=)\s*0\b", norm_s))
                    if len(parent_anc_sigs) >= 2 or (sub_kind in seen_kinds) or (parent_has_nonvan and sub_has_nonvan):
                        return _reject(
                            "GATE_4_5_ANTI_VACUITY",
                            "REDUCTION_EQUIVALENCE_PING_PONG",
                            (
                                f"Subgoal {idx_s} (`{norm_s}`) repackages `{node_id}` within the same analytic rank-0 "
                                f"equivalence class ({parent_sig[1]} -> {sub_kind}). Do NOT bounce between `finrank=0`, "
                                "`rank=0`, `Finite E.Point`, and pointwise torsion; introduce genuine arithmetic/analytic "
                                "objects (Selmer groups, Heegner points, Kolyvagin cohomology classes, modular parametrizations, "
                                "height pairings, or L-value bounds)."
                            ),
                        )

            for idx_s, norm_s in enumerate(sub_types, 1):
                if _is_generic_abstract_algebra_subgoal(norm_s):
                    return _reject(
                        "GATE_6_NON_TRIVIALITY",
                        "REDUCTION_GENERIC_ALGEBRA_LEAF",
                        (
                            f"Subgoal {idx_s} (`{norm_s}`) is a generic abstract algebra lemma with no "
                            "elliptic-curve / L-function content. Prove textbook algebra helpers INLINE "
                            "inside your Lean file instead of spawning a new DAG leaf!"
                        ),
                    )

            false_univ_reason = _detect_false_universalization(node_type_expr, sub_types)
            if false_univ_reason:
                return _reject(
                    "GATE_4_5_ANTI_VACUITY",
                    "REDUCTION_FALSE_UNIVERSALIZATION",
                    false_univ_reason,
                )

            ok2, rc2, msg2 = self._static_escape_hatch_scan(lean_code)
            if not ok2:
                return _reject("GATE_2_STATIC_SCAN", rc2, msg2)

            # Sesli oracle'un V1 ön-filtresi (duvarın kendi taramasına EK kural).
            if _sound_oracle_enabled():
                v1_reasons = bsd_verify.policy_scan(
                    lean_code,
                    verified_module_names=sorted(p.stem for p in self.verified_dir.glob("*.lean")),
                )
                if v1_reasons:
                    return _reject(
                        "GATE_2_STATIC_SCAN",
                        "GATE2_FORBIDDEN_ESCAPE_HATCH",
                        "\n".join(v1_reasons),
                    )

            clean_code = _strip_comments_and_strings(lean_code)
            headers = _extract_theorem_headers(clean_code)
            thms = extract_lean_theorem_names(lean_code)
            if not thms:
                return _reject(
                    "GATE_2_DECLARATION_SCAN",
                    "GATE2_NO_THEOREM",
                    "No `theorem` or `lemma` declaration found in Lean submission.",
                )

            chosen_thm = reduction_theorem_name if (reduction_theorem_name and reduction_theorem_name in thms) else thms[-1]

            safe_stem = re.sub(r"[^A-Za-z0-9_]", "_", stem_hint).strip("_") or "DagRed"
            uid = f"{safe_stem}_{int(time.time() * 1000) % 1000000}"
            cand_stem = f"C_{uid}"
            audit_stem = f"__WallAudit_{uid}"
            cand_file = self.candidates_dir / f"{cand_stem}.lean"
            audit_file = self.candidates_dir / f"{audit_stem}.lean"

            try:
                # Gate 3: real Lean 4.33.1 kernel compilation of candidate module
                cand_olean = self.lean_dir / ".lake" / "build" / "lib" / "lean" / "BSD" / "Candidates" / f"{cand_stem}.olean"
                atomic_write_text_safe(cand_file, lean_code.strip() + "\n")
                ok3, _rc3, out3 = _run_lake_env_lean(self.lean_dir, cand_file, self.lake_timeout_s, olean_out=cand_olean)
                if not ok3:
                    return _reject(
                        "GATE_3_LAKE_BUILD",
                        "LEAN_COMPILE_ERROR",
                        extract_lean_compiler_errors(out3),
                        lean_output=out3,
                        theorems_declared=thms,
                    )

                # Gate 4 (kernel tip kilidi) + Gate 5 (aksiyom denetimi)
                if _sound_oracle_enabled():
                    # SESLİ YOL: indirgeme zinciri kernel'de doğrulanır.
                    vres = bsd_verify.verify_reduction(
                        reduction_thm=chosen_thm,
                        child_types=sub_types,
                        parent_type=node_type_expr,
                        lean_dir=self.lean_dir,
                        module_name=f"BSD.Candidates.{cand_stem}",
                    )
                    out4 = vres.lean_log
                    if not vres.ok:
                        stage, code = _sound_gate_mapping(vres.failed_gate, reduction=True)
                        return _reject(
                            stage,
                            code,
                            "\n".join(vres.reasons) or "Sesli oracle reddi.",
                            lean_output=out3,
                            axiom_output=out4,
                            theorems_declared=thms,
                            chosen_theorem=chosen_thm,
                        )
                else:
                    # Gate 4: kernel lock on exact reduction implication Sub_0 → ... → Sub_{k-1} → Parent
                    sub_defs = [f"def __sub_{i} : Prop := ({st})" for i, st in enumerate(sub_types)]
                    arrow_chain = " → ".join([f"__sub_{i}" for i in range(len(sub_types))] + [f"({node_type_expr})"])
                    audit_lines = [
                        "import Statement",
                        "import BSD",
                        f"import BSD.Candidates.{cand_stem}",
                        "",
                        *sub_defs,
                        "",
                        *[f"#print axioms _root_.{t}" for t in thms],
                        "",
                        f"theorem __kernel_node_reduction_lock : {arrow_chain} :=",
                        f"  _root_.{chosen_thm}",
                        "#print axioms __kernel_node_reduction_lock",
                    ]
                    expected_audit_thms = list(thms) + ["__kernel_node_reduction_lock"]
                    atomic_write_text_safe(audit_file, "\n".join(audit_lines) + "\n")
                    ok4, _rc4, out4 = _run_lake_env_lean(self.lean_dir, audit_file, self.lake_timeout_s)
                    if not ok4:
                        return _reject(
                            "GATE_4_KERNEL_LOCK",
                            "REDUCTION_TYPE_MISMATCH",
                            (
                                f"Reduction theorem `{chosen_thm}` does NOT prove `Sub_1 → ... → {node_id}`.\n"
                                + extract_lean_compiler_errors(out4)
                            ),
                            lean_output=out3,
                            axiom_output=out4,
                            theorems_declared=thms,
                            chosen_theorem=chosen_thm,
                        )

                    # Gate 5: transitive axiom audit
                    ax_ok, bad_axioms, ax_msg = verify_kernel_axiom_output(
                        out4, expected_audit_thms, allowed_axioms=KERNEL_ALLOWED_AXIOMS
                    )
                    if not ax_ok:
                        return _reject(
                            "GATE_5_AXIOM_AUDIT",
                            "UNAUTHORIZED_AXIOMS" if bad_axioms else "MISSING_AXIOM_AUDIT",
                            f"{ax_msg} (disallowed={bad_axioms})",
                            lean_output=out3,
                            axiom_output=out4,
                            theorems_declared=thms,
                            chosen_theorem=chosen_thm,
                        )

                # Gate 4.5: Batched Single-Invocation Anti-Vacuity & Anti-Farming Kernel Probes
                # Runs TrivProbe (strengthened against wrappers), TautProbe, FalsifyProbe, and
                # JointVacuityProbe (catches contradictory pairs P, ¬P → Target) in ONE `lake env lean`
                # invocation (~40s instead of ~500s for 4 subgoals) with fail-closed canary audit.
                probe_timeout = min(240, self.lake_timeout_s)
                batch_file = self.candidates_dir / f"__Gate45Batch_{uid}.lean"
                batch_lines: list[str] = [
                    "import Statement",
                    "import BSD",
                    f"import BSD.Candidates.{cand_stem}",
                    "",
                ]
                for i, stype in enumerate(sub_types):
                    batch_lines.extend([
                        f"theorem __trivial_restatement_{i} : ({stype}) → ({node_type_expr}) := by",
                        "  intro h",
                        "  first",
                        "  | exact h",
                        "  | exact h trivial",
                        "  | exact h.1",
                        "  | exact h.2",
                        "  | (tauto)",
                        "  | (simp_all)",
                        f"#print axioms __trivial_restatement_{i}",
                        "",
                        f"theorem __taut_sub_{i} : ({stype}) := by",
                        "  first",
                        "  | (trivial)",
                        "  | (intro; rfl)",
                        "  | (intros; rfl)",
                        "  | (decide; done)",
                        "  | (omega; done)",
                        "  | (norm_num; done)",
                        "  | (simp; done)",
                        f"#print axioms __taut_sub_{i}",
                        "",
                        f"theorem __refute_sub_{i} : ¬ ({stype}) := by",
                        "  first",
                        "  | (intro h; exact False.elim h)",
                        "  | (decide; done)",
                        "  | (omega; done)",
                        "  | (norm_num; done)",
                        "  | (intro h; simp at h; done)",
                        "  | (intro h; simp at h; omega)",
                        f"#print axioms __refute_sub_{i}",
                        "",
                    ])

                joint_arrow = " → ".join([f"({st})" for st in sub_types] + ["False"])
                batch_lines.extend([
                    f"theorem __joint_vacuity : {joint_arrow} := by",
                    "  intros",
                    "  first",
                    "  | contradiction",
                    "  | (tauto)",
                    "  | (simp_all)",
                    "#print axioms __joint_vacuity",
                    "",
                    "theorem __probe_canary : True := trivial",
                    "#print axioms __probe_canary",
                ])

                atomic_write_text_safe(batch_file, "\n".join(batch_lines) + "\n")
                _ok_b, _rc_b, out_batch = _run_lake_env_lean(self.lean_dir, batch_file, probe_timeout)

                canary_ok, _cbad, _cmsg = verify_kernel_axiom_output(
                    out_batch, ["__probe_canary"], allowed_axioms=KERNEL_ALLOWED_AXIOMS
                )
                if not canary_ok:
                    return _reject(
                        "GATE_4_5_ANTI_VACUITY",
                        "GATE45_PROBE_EXECUTION_ERROR",
                        (
                            "Gate 4.5 Anti-Vacuity batch probe failed to complete cleanly (fail-closed).\n"
                            + extract_lean_compiler_errors(out_batch)[:1200]
                        ),
                        lean_output=out3,
                        axiom_output=out_batch,
                        theorems_declared=thms,
                    )

                for i, stype in enumerate(sub_types):
                    triv_proved, _, _ = verify_kernel_axiom_output(
                        out_batch, [f"__trivial_restatement_{i}"], allowed_axioms=KERNEL_ALLOWED_AXIOMS
                    )
                    if triv_proved:
                        return _reject(
                            "GATE_4_5_ANTI_VACUITY",
                            "REDUCTION_TRIVIAL_RESTATEMENT",
                            (
                                f"Subgoal {i} (`{stype}`) trivially implies parent node `{node_id}` "
                                "(definitional/wrapper restatement is forbidden)."
                            ),
                            lean_output=out3,
                            theorems_declared=thms,
                        )
                    taut_proved, _, _ = verify_kernel_axiom_output(
                        out_batch, [f"__taut_sub_{i}"], allowed_axioms=KERNEL_ALLOWED_AXIOMS
                    )
                    if taut_proved:
                        return _reject(
                            "GATE_4_5_ANTI_VACUITY",
                            "REDUCTION_TAUTOLOGICAL_SUBGOAL",
                            (
                                f"Subgoal {i} (`{stype}`) is trivially provable inline; "
                                "prove it directly inside your reduction instead of spawning a busywork leaf."
                            ),
                            lean_output=out3,
                            theorems_declared=thms,
                        )
                    fals_proved, _, _ = verify_kernel_axiom_output(
                        out_batch, [f"__refute_sub_{i}"], allowed_axioms=KERNEL_ALLOWED_AXIOMS
                    )
                    if fals_proved:
                        return _reject(
                            "GATE_4_5_ANTI_VACUITY",
                            "VACUOUS_OR_FALSE_SUBGOAL",
                            f"Subgoal {i} (`{stype}`) was formally REFUTED (`¬ Sub_i` proved by Lean kernel)!",
                            lean_output=out3,
                            theorems_declared=thms,
                        )

                joint_proved, _, _ = verify_kernel_axiom_output(
                    out_batch, ["__joint_vacuity"], allowed_axioms=KERNEL_ALLOWED_AXIOMS
                )
                if joint_proved:
                    return _reject(
                        "GATE_4_5_ANTI_VACUITY",
                        "JOINTLY_VACUOUS_SUBGOALS",
                        (
                            "Subgoals are jointly contradictory (`Sub_0 → ... → Sub_{k-1} → False` "
                            "was formally proved by Lean kernel — vacuous explosion cheat rejected)!"
                        ),
                        lean_output=out3,
                        theorems_declared=thms,
                    )

                clean_sigs = [f"{nm} {hd.split(nm, 1)[-1].strip()}".strip() for nm, hd in headers]
                self._verify_immutability()

                ok7, prom_mod, prom_file, out7, err7 = self._promote_verified_module(
                    uid=uid,
                    lean_code=lean_code,
                    headers=headers,
                    thms=thms,
                    clean_sigs=clean_sigs,
                    claimed_target=f"REDUCTION:{node_id}",
                    code_sha=code_sha,
                    persist_promotion=persist_promotion,
                )
                if not ok7:
                    return _reject(
                        "GATE_7_PROMOTION_BUILD",
                        "PROMOTION_LAKE_FAILED",
                        err7,
                        lean_output=out7,
                        theorems_declared=thms,
                        theorem_signatures=clean_sigs,
                    )

                return WallSubmissionResult(
                    accepted=True,
                    stage_reached="GATE_7_PROMOTED",
                    lean_output=out3,
                    axiom_output=out4,
                    theorems_declared=thms,
                    theorem_signatures=clean_sigs,
                    promoted_module=prom_mod,
                    promoted_path=str(prom_file),
                    claimed_target=f"REDUCTION:{node_id}",
                    breakthrough_dir="",
                    breakthrough_halt=False,
                    chosen_theorem=chosen_thm,
                    code_sha256=code_sha,
                    elapsed_s=round(time.perf_counter() - t0, 3),
                )
            finally:
                self._sweep_candidates()

    # ------------------------------------------------------------- geriye uyumlu submit()
    def submit(
        self,
        lean_code: str,
        *,
        target: BSDTarget | None = None,
        stem_hint: str = "Cand",
        target_theorem_name: str | None = None,
        persist_promotion: bool = True,
    ) -> WallSubmissionResult:
        """Geriye uyumlu gönderim arayüzü (`target` verilirse `submit_dag_direct_close` delegasyonu)."""
        with self._wall_lock():
            if target is not None:
                return self.submit_dag_direct_close(
                    lean_code,
                    node_id=target.target_id,
                    node_type_expr=target.lean_type,
                    challenge_target=target.target_id if target.millennium_halt else "",
                    millennium_halt=target.millennium_halt,
                    target_theorem_name=target_theorem_name,
                    stem_hint=stem_hint,
                    persist_promotion=persist_promotion,
                )
            # Target=None: strictly forbidden for unanchored farming unless explicitly audited via reduction
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_4_KERNEL_LOCK",
                rejection_code="UNANCHORED_SUBMISSION_FORBIDDEN",
                rejection_detail=(
                    "Unanchored submissions (`target=None`) are forbidden under Zero-Escape policy. "
                    "Use `submit_dag_direct_close` or `submit_dag_verified_reduction`."
                ),
                code_sha256=hashlib.sha256((lean_code or "").encode("utf-8")).hexdigest(),
            )

    # ------------------------------------------------------- kesin paket
    def _package_breakthrough(
        self, *, target: BSDTarget, chosen_thm: str, lean_code: str, axiom_out: str, code_sha: str
    ) -> Path:
        ts = time.strftime("%Y%m%d_%H%M%S")
        b_dir = self.reports_dir / f"BREAKTHROUGH_{target.target_id.upper()}_{ts}"
        b_dir.mkdir(parents=True, exist_ok=True)
        ver_snap = b_dir / "Verified"
        ver_snap.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.statement_path, b_dir / "Statement.lean")
        if self.challenge_path.exists():
            shutil.copy2(self.challenge_path, b_dir / "Challenge.lean")
        shutil.copy2(self.lakefile_path, b_dir / "lakefile.toml")
        for vf in sorted(self.verified_dir.glob("*.lean")):
            shutil.copy2(vf, ver_snap / vf.name)
        atomic_write_text_safe(b_dir / "Solution.lean", lean_code)
        atomic_write_text_safe(b_dir / "axiom_audit.txt", axiom_out)
        atomic_write_text_safe(b_dir / "METADATA.json", json.dumps({
            "target": target.target_id,
            "lean_type": target.lean_type,
            "chosen_theorem": chosen_thm,
            "code_sha256": code_sha,
            "statement_sha256": _sha256_file(self.statement_path),
            "lakefile_sha256": _sha256_file(self.lakefile_path),
            "package": "bsd_v1_lean",
            "note": "Run inside proofs/bsd_v1_lean or copy Solution.lean to verify independently.",
            "verify_cmd": "lake build BSD",
        }, ensure_ascii=False, indent=2))
        return b_dir
