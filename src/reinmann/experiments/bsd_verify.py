"""src/reinmann/experiments/bsd_verify.py — BSD kernel kabul oracle'ı (SESLİ / sound).

Bu modül, "kernel duvarı"nın (bsd_kernel_engine.py) ve salt-okunur korpus
denetim betiğinin (scripts/audit_bsd_corpus.py) ORTAK kullandığı bağımsız,
deterministik Lean 4 kabul doğrulayıcısıdır.

Kabul ilkesi — FAIL-CLOSED
--------------------------
Herhangi bir iç hata, timeout, eksik araç veya belirsiz sonuç **RED** demektir.
Hiçbir koşulda istisna yutulup "kabul" üretilmez.

Kapılar (sırayla çalışır, ilk RED döner):
  V1 POLICY_SCAN  — hızlı ön-filtre. OTORİTE DEĞİLDİR (yanlış pozitif üretebilir).
  V2 COMPILE      — gerçek Lean 4.33.1 kernel derlemesi; `.olean` üretimi zorunlu.
  V3 TYPE_LOCK    — OTORİTE BURASI. Kernel seviyesinde birebir tip kilidi.
  V4 AXIOM_AUDIT  — modüldeki TÜM bildirimler için aksiyom denetimi.
  V5 LEAN4CHECKER — opsiyonel olean replay (yoksa SKIPPED olarak kaydedilir).

V1'in "OTORİTE DEĞİL" oluşu şu anlama gelir: V1'in kabul etmesi hiçbir şeyi
kanıtlamaz. Asıl yetki V3 + V4'tür.

MUTASYON KONTROLÜ
-----------------
`BSD_SOUND_ORACLE=0` ortam değişkeni **eski (ses'siz) oracle** modunu açar:
yalnızca V1 + V2 çalışır, V3 (tip kilidi) ve V4 (aksiyom denetimi) atlanır.
Bu mod, eski duvarın "derlerse kabul et" davranışını temsil eder ve yeni
oracle'ın gerçekten fark yarattığını testlerde göstermek için kullanılır.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

DEFAULT_BSD_LEAN_DIR: Path = (
    Path(__file__).resolve().parents[3] / "proofs" / "bsd_v1_lean"
).resolve()

#: V4'te izin verilen aksiyom kümesi — TAM OLARAK bu küme.
ALLOWED_AXIOMS: frozenset[str] = frozenset(
    {"propext", "Classical.choice", "Quot.sound"}
)

#: V1'de `set_option` için beyaz liste (yalnızca bu adlar serbesttir).
ALLOWED_SET_OPTIONS: frozenset[str] = frozenset(
    {"maxHeartbeats", "synthInstance.maxHeartbeats", "maxRecDepth"}
)
ALLOWED_SET_OPTION_PREFIXES: tuple[str, ...] = ("linter.",)

#: V1'de yasaklı Lean yapıları. `(?<![\w.])` öneki, `Nat.constant` gibi
#: nitelikli erişimlerde yanlış pozitif üretmemek içindir.
FORBIDDEN_TOKENS: tuple[tuple[str, str], ...] = (
    (r"(?<![\w.])sorry(?![\w])", "sorry"),
    (r"(?<![\w.])sorryAx(?![\w])", "sorryAx"),
    (r"(?<![\w.])admit(?![\w])", "admit"),
    (r"(?<![\w.])axiom(?![\w])", "axiom declaration"),
    (r"(?<![\w.])constant(?![\w])", "constant declaration"),
    (r"(?<![\w.])opaque(?![\w])", "opaque"),
    (r"(?<![\w.])unsafe(?![\w])", "unsafe"),
    (r"(?<![\w.])partial(?![\w])", "partial"),
    (r"(?<![\w.])implemented_by(?![\w])", "implemented_by attribute"),
    (r"(?<![\w.])extern(?![\w])", "extern attribute"),
    (r"(?<![\w.])csimp(?![\w])", "csimp attribute"),
    (r"(?<![\w.])native_decide(?![\w])", "native_decide"),
)

#: V1'de yasaklı metaprogramlama — kaçış kapısı üretmek için kullanılır.
FORBIDDEN_METAPROGRAMMING: tuple[tuple[str, str], ...] = (
    (r"(?<![\w.])macro(?![\w])", "macro"),
    (r"(?<![\w.])elab(?![\w])", "elab"),
    (r"(?<![\w.])syntax(?![\w])", "syntax"),
    (r"(?<![\w.])initialize(?![\w])", "initialize"),
    (r"(?<![\w.])run_cmd(?![\w])", "run_cmd"),
)

#: Adayların YAZAMAYACAĞI korumalı namespace'ler (tam eşleşme).
PROTECTED_NAMESPACES: frozenset[str] = frozenset(
    {"Statement", "Challenge", "BSD", "BSD.Core", "BSD.Candidates", "BSD.Verified"}
)

#: Korumalı namespace'lerin alt yolları da yazılamaz (`BSD.Core.*` vb.).
#: `BSD.Verified.Attempt_<id>` motorun kendi adlandırma geleneğidir ve serbesttir;
#: korpusun kendisi `BSD.Verified.<mevcut modül>` adıyla yazılamaz.
PROTECTED_NAMESPACE_PREFIXES: tuple[str, ...] = (
    "Statement.",
    "Challenge.",
    "BSD.Core.",
    "BSD.Candidates.",
)

#: `import Challenge` yasak (Challenge.lean yalnız hedef, kanıt kaynağı değil).
IMPORT_CHALLENGE_RE = re.compile(r"^\s*import\s+Challenge\b", re.MULTILINE)

#: Tip kilidi denetim dosyasının zorunlu başlıkları (spec birebir).
TYPE_LOCK_IMPORTS: tuple[str, ...] = (
    "import Mathlib",
    "import FormalConjectures.Millennium.BSD",
    "import Statement",
)


@dataclass
class VerifyResult:
    """Doğrulama sonucu — fail-closed."""

    ok: bool
    failed_gate: str | None = None
    reasons: list[str] = field(default_factory=list)
    axioms: dict[str, list[str]] = field(default_factory=dict)
    lean_log: str = ""
    toolchain: str = ""
    mathlib_rev: str = ""
    duration_s: float = 0.0
    #: Atlanan (opsiyonel) kapılar — ör. {"V5": "SKIPPED: lean4checker yok"}.
    skipped: dict[str, str] = field(default_factory=dict)
    #: Hangi kapılar çalıştı / hangi sırayla geçti.
    gates: list[str] = field(default_factory=list)
    #: Type-lock'ta kanıtlanan teoremin tam adı (varsa).
    locked_theorem: str = ""
    #: V3'te geçen varyant: "plain" | "at" | "".
    lock_variant: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "failed_gate": self.failed_gate,
            "reasons": list(self.reasons),
            "axioms": {k: list(v) for k, v in self.axioms.items()},
            "toolchain": self.toolchain,
            "mathlib_rev": self.mathlib_rev,
            "duration_s": round(self.duration_s, 3),
            "skipped": dict(self.skipped),
            "gates": list(self.gates),
            "locked_theorem": self.locked_theorem,
            "lock_variant": self.lock_variant,
        }


# ---------------------------------------------------------------------------
# Yorum / string duyarlı tarayıcı
# ---------------------------------------------------------------------------


def strip_lean_comments_and_strings(src: str) -> str:
    """Lean kaynak kodundan yorumları ve string literal'leri boşlukla değiştirir.

    Satır yapısı korunur (satır numaraları değişmez). Kaçışlı string'ler,
    iç içe `/- -/` blok yorumları ve `--` satır yorumları desteklenir.
    """
    out: list[str] = []
    i = 0
    n = len(src or "")
    block_depth = 0
    while i < n:
        ch = src[i]
        if block_depth > 0:
            if ch == "/" and i + 1 < n and src[i + 1] == "-":
                block_depth += 1
                out.append("  ")
                i += 2
                continue
            if ch == "-" and i + 1 < n and src[i + 1] == "/":
                block_depth -= 1
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "-":
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == "-" and i + 1 < n and src[i + 1] == "-":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == '"':
            out.append(" ")
            i += 1
            while i < n:
                c = src[i]
                if c == "\\" and i + 1 < n:
                    out.append(" ")
                    out.append(" " if src[i + 1] != "\n" else "\n")
                    i += 2
                    continue
                if c == '"':
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if c == "\n" else " ")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _forbidden_hits(code: str, patterns: Iterable[tuple[str, str]]) -> list[str]:
    hits: list[str] = []
    for pat, label in patterns:
        if re.search(pat, code):
            hits.append(label)
    return hits


def _set_option_names(code: str) -> list[str]:
    """Kaynak kodda geçen `set_option` seçenek adlarını döndürür."""
    names: list[str] = []
    for m in re.finditer(r"(?<![\w.])set_option\s+([A-Za-z_][A-Za-z0-9_.]*)", code):
        names.append(m.group(1))
    return names


def _declared_namespaces(code: str) -> list[str]:
    """Kaynak kodda `namespace X` ile açılan namespace yolları."""
    return [
        m.group(1).strip()
        for m in re.finditer(r"(?m)^\s*namespace\s+([A-Za-z_][A-Za-z0-9_.'«»]*)", code)
    ]


# ---------------------------------------------------------------------------
# V1 — POLICY_SCAN (ön-filtre, otorite değil)
# ---------------------------------------------------------------------------


def policy_scan(lean_code: str, *, verified_module_names: Iterable[str] = ()) -> list[str]:
    """V1 ön-filtre. İhlal listesini döndürür (boş liste = temiz).

    Yorum ve string'lere duyarlıdır: yorumda geçen `sorry` red sebebi DEĞİLDİR.
    """
    reasons: list[str] = []
    if not lean_code or not lean_code.strip():
        return ["V1: boş Lean kodu."]
    clean = strip_lean_comments_and_strings(lean_code)

    if IMPORT_CHALLENGE_RE.search(clean):
        reasons.append(
            "V1: `import Challenge` yasak (Challenge.lean yalnız hedef, kanıt kaynağı değil)."
        )

    for label in _forbidden_hits(clean, FORBIDDEN_TOKENS):
        reasons.append(f"V1: yasaklı Lean yapısı `{label}`.")
    for label in _forbidden_hits(clean, FORBIDDEN_METAPROGRAMMING):
        reasons.append(f"V1: yasaklı metaprogramlama `{label}`.")

    for opt in _set_option_names(clean):
        if opt in ALLOWED_SET_OPTIONS:
            continue
        if any(opt.startswith(p) for p in ALLOWED_SET_OPTION_PREFIXES):
            continue
        reasons.append(
            f"V1: beyaz liste dışı `set_option {opt}` "
            f"(izinli: {sorted(ALLOWED_SET_OPTIONS)} + linter.*)."
        )

    verified_mods = {m for m in verified_module_names if m}
    for ns in _declared_namespaces(clean):
        head = ns.split(".")[0]
        if ns in PROTECTED_NAMESPACES:
            reasons.append(f"V1: korumalı namespace `{ns}` içine yazılamaz.")
            continue
        if ns.startswith(PROTECTED_NAMESPACE_PREFIXES):
            reasons.append(f"V1: korumalı namespace `{ns}` içine yazılamaz.")
            continue
        if head == "BSD" and len(ns.split(".")) == 2:
            leaf = ns.split(".")[1]
            if leaf in verified_mods:
                reasons.append(
                    f"V1: korpus modülü `BSD.Verified.{leaf}` içine yazılamaz "
                    "(yalnız `BSD.Verified.Attempt_<id>` kullanın)."
                )
    return reasons


# ---------------------------------------------------------------------------
# Bildirim (declaration) çıkarımı
# ---------------------------------------------------------------------------

_NS_OPEN_RE = re.compile(r"^\s*namespace\s+([^\s]+)")
_NS_END_RE = re.compile(r"^\s*end\s*([^\s]*)")
_DECL_RE = re.compile(
    r"^\s*(?P<mods>(?:@\[[^\]]*\]\s*|(?:private|protected|noncomputable|nonrec|scoped|local|unsafe|partial)\s+)*)"
    r"(?P<kw>theorem|lemma|def|abbrev|instance|structure|class|inductive)\s+"
    r"(?P<name>[^\s({\[:]+)"
)


def extract_declarations(lean_code: str) -> list[dict[str, Any]]:
    """Kaynaktaki bildirimleri (namespace tam yolu ile) listeler.

    `private` bildirimler de listelenir (V4 denetimi için) ama tip kilidi
    aday listesine alınmaz (Lean's özel adlandırması erişilemez).
    """
    clean = strip_lean_comments_and_strings(lean_code)
    stack: list[str] = []
    out: list[dict[str, Any]] = []
    for raw in clean.splitlines():
        line = raw.strip()
        if not line:
            continue
        m_ns = _NS_OPEN_RE.match(line)
        if m_ns:
            stack.append(m_ns.group(1).strip())
            continue
        m_end = _NS_END_RE.match(line)
        if m_end:
            name = m_end.group(1).strip()
            if name:
                # `end Foo` — en üstteki eşleşen namespace'i kapat
                for idx in range(len(stack) - 1, -1, -1):
                    if stack[idx] == name or stack[idx].split(".")[-1] == name:
                        del stack[idx:]
                        break
            else:
                if stack:
                    stack.pop()
            continue
        m_decl = _DECL_RE.match(line)
        if not m_decl:
            continue
        mods = m_decl.group("mods") or ""
        name = m_decl.group("name")
        out.append(
            {
                "kind": m_decl.group("kw"),
                "name": name,
                "full_name": ".".join([*stack, name]) if stack else name,
                "private": "private" in mods,
                "namespace": ".".join(stack),
            }
        )
    return out


def extract_theorem_names(lean_code: str) -> list[str]:
    """Kilit adayı olabilecek (herkese açık) theorem/lemma adlarını döndürür."""
    return [
        d["full_name"]
        for d in extract_declarations(lean_code)
        if d["kind"] in ("theorem", "lemma") and not d["private"]
    ]


# ---------------------------------------------------------------------------
# Lean çalıştırma altyapısı
# ---------------------------------------------------------------------------

_TOOLCHAIN_CACHE: dict[str, dict[str, Any]] = {}
_TOOLCHAIN_LOCK = __import__("threading").Lock()


def _probe_script_path() -> Path:
    d = Path(tempfile.gettempdir()) / "bsd_verify"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "probe_env.py"
    if not p.exists():
        p.write_text(
            "import json, os, shutil\n"
            "print(json.dumps({\n"
            "    'lean': shutil.which('lean') or '',\n"
            "    'LEAN_PATH': os.environ.get('LEAN_PATH', ''),\n"
            "}))\n",
            encoding="utf-8",
        )
    return p


def _lake_binary() -> Path | None:
    found = shutil.which("lake")
    if found:
        return Path(found)
    for name in ("lake.exe", "lake"):
        cand = Path.home() / ".elan" / "bin" / name
        if cand.exists():
            return cand
    return None


def toolchain_info(lean_dir: Path) -> dict[str, Any]:
    """`lake env` üzerinden LEAN_PATH / lean binary bilgisini bir kez çözer (cache)."""
    key = str(Path(lean_dir).resolve())
    with _TOOLCHAIN_LOCK:
        if key in _TOOLCHAIN_CACHE:
            return _TOOLCHAIN_CACHE[key]
    lake = _lake_binary()
    info: dict[str, Any] = {
        "lean": "",
        "lean_path": "",
        "toolchain": "",
        "mathlib_rev": "",
        "error": "",
    }
    lean_root = Path(lean_dir).resolve()
    tc_file = lean_root / "lean-toolchain"
    if tc_file.exists():
        info["toolchain"] = tc_file.read_text(encoding="utf-8").strip()
    lake_file = lean_root / "lakefile.toml"
    if lake_file.exists():
        txt = lake_file.read_text(encoding="utf-8")
        m = re.search(r'name\s*=\s*"mathlib".*?rev\s*=\s*"([^"]+)"', txt, re.DOTALL)
        if m:
            info["mathlib_rev"] = m.group(1)
    if lake is not None:
        try:
            proc = subprocess.run(
                [str(lake), "env", sys.executable, str(_probe_script_path())],
                cwd=str(lean_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            if proc.returncode == 0 and lines:
                data = json.loads(lines[-1])
                info["lean"] = str(data.get("lean") or "")
                info["lean_path"] = str(data.get("LEAN_PATH") or "")
        except Exception as exc:  # noqa: BLE001
            info["error"] = f"lake env probe failed: {exc}"
    with _TOOLCHAIN_LOCK:
        _TOOLCHAIN_CACHE[key] = info
    return info


def _run_lean(
    lean_dir: Path,
    workdir: Path,
    rel_file: str,
    *,
    extra_lean_path: Sequence[str] = (),
    timeout_s: int = 900,
    olean_out: str | None = None,
) -> tuple[bool, str]:
    """Lean 4.33.1 kernel'ini doğrudan çalıştırır.

    `lake env` yalnızca bir kez (cache) çalışır; sonrasında doğrudan `lean`
    binary kullanılır — aynı kernel, sıfır tekrar maliyet.
    """
    info = toolchain_info(Path(lean_dir))
    lean_bin = info.get("lean") or ""
    if not lean_bin or not Path(lean_bin).exists():
        return False, f"LEAN_NOT_FOUND: {info.get('error') or 'lean binary bulunamadı'}"
    env = dict(os.environ)
    parts = [str(p) for p in extra_lean_path if p]
    if info.get("lean_path"):
        parts.append(info["lean_path"])
    env["LEAN_PATH"] = os.pathsep.join(parts)
    cmd = [lean_bin]
    if olean_out:
        cmd.extend(["-o", str(Path(workdir) / olean_out)])
    cmd.append(str(Path(workdir) / rel_file))
    last_log = ""
    for attempt in range(3):
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workdir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return False, f"LEAN_TIMEOUT ({timeout_s}s): {rel_file}"
        except Exception as exc:  # noqa: BLE001
            return False, f"LEAN_SPAWN_ERROR: {exc}"
        last_log = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode == 0:
            return True, last_log
        # OneDrive üzerinde eşzamanlı olean okumaları ara sıra GEÇİCİ I/O
        # hatası verir ("failed to read file ..."). Bu bir doğrulama sonucu
        # DEĞİLDİR: aynı denetim yeniden çalıştırılır (fail-closed korunur).
        if "failed to read file" in last_log and attempt < 2:
            time.sleep(2.0 + attempt)
            continue
        return False, last_log
    return False, last_log or "LEAN_FAILED"


# ---------------------------------------------------------------------------
# V4 yardımcıları — tüm bildirimlerin aksiyom denetimi
# ---------------------------------------------------------------------------

def _audit_source(modules: Sequence[str], replica: str | None = None) -> str:
    """Verilen modüllerin TÜM bildirimlerini aksiyom denetiminden geçiren dosya.

    `Lean.collectAxioms` + `env.header.moduleData` sayesinde private dahil
    HER bildirim denetlenir (sadece `theorem`/`lemma` değil).

    `replica` verilirse, tip-kilit dosyasındaki ANONİM `example` ile birebir
    aynı terimi taşıyan adlandırılmış bir bildirim denetlenir (Lean anonim
    `example` bildirimini modül verisine yazmadığı için doğrudan sayılamaz;
    replika aynı terimi taşıdığından aksiyom kümesi birebir aynıdır).
    """
    uniq = list(dict.fromkeys(m for m in modules if m))
    imports = "\n".join(f"import {m}" for m in uniq)
    targets = ", ".join(f"`{m}" for m in uniq)
    replica_block = ""
    replica_probe = ""
    if replica:
        replica_block = f"{replica}\n\n"
        replica_probe = (
            '  let raxs ← Lean.collectAxioms `__audit_example_replica\n'
            '  Lean.logInfo m!"AXIOM __audit_example_replica :: {raxs.toList}"\n'
        )
    return f"""import Lean
{imports}

{replica_block}open Lean Elab Command in
run_cmd do
{replica_probe}  let env ← Lean.getEnv
  let targets := [{targets}]
  for target in targets do
    let mut found := false
    for h : i in [0:env.header.moduleNames.size] do
      if env.header.moduleNames[i] == target then
        found := true
        for ci in env.header.moduleData[i]!.constants do
          let axs ← Lean.collectAxioms ci.name
          Lean.logInfo m!"AXIOM {{ci.name}} :: {{axs.toList}}"
    if !found then
      Lean.logError m!"AUDIT_MODULE_NOT_FOUND {{target}}"
"""


def _parse_axiom_lines(lean_output: str) -> dict[str, list[str]]:
    """`AXIOM <decl> :: [a, b]` satırlarını sözlüğe çevirir."""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"^AXIOM\s+(\S+)\s*::\s*\[([^\]]*)\]", lean_output or "", re.MULTILINE):
        name = m.group(1).strip()
        axs = [
            tok.strip().strip("'\"")
            for tok in re.split(r"[,\s]+", m.group(2).strip())
            if tok.strip()
        ]
        out[name] = axs
    return out


def _unauthorized_axioms(axioms: dict[str, list[str]]) -> list[str]:
    bad: list[str] = []
    for decl, axs in sorted(axioms.items()):
        for ax in axs:
            if ax not in ALLOWED_AXIOMS:
                bad.append(f"{decl} → {ax}")
    return bad


def _sorry_warnings(lean_output: str) -> list[str]:
    """Lean'in 'declaration uses `sorry`' uyarılarını toplar (private bildirimler için)."""
    hits: list[str] = []
    for line in (lean_output or "").splitlines():
        if re.search(r"declaration uses\s+[`']?sorry", line):
            hits.append(line.strip())
    return hits


# ---------------------------------------------------------------------------
# Ana doğrulama API'si
# ---------------------------------------------------------------------------


def _sound_enabled() -> bool:
    """`BSD_SOUND_ORACLE` bayrağı (varsayılan 1 = sesli oracle)."""
    return str(os.environ.get("BSD_SOUND_ORACLE", "1")).strip() not in ("0", "false", "False", "off", "no")


def _new_workdir(explicit: Path | str | None) -> Path:
    if explicit is not None:
        wd = Path(explicit)
        wd.mkdir(parents=True, exist_ok=True)
        return wd.resolve()
    base = Path(tempfile.gettempdir()) / "bsd_verify"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="bsd_verify_", dir=str(base))).resolve()


def _unique_stem(prefix: str) -> str:
    return f"{prefix}_{int(time.time() * 1000) % 1000000}"


def _verified_module_names(lean_dir: Path) -> list[str]:
    vdir = Path(lean_dir) / "BSD" / "Verified"
    if not vdir.exists():
        return []
    return sorted(p.stem for p in vdir.glob("*.lean"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def verify_candidate(
    candidate_path: Path | str,
    target_type: str,
    workdir: Path | str | None = None,
    *,
    lean_dir: Path | str | None = None,
    timeout_s: int = 900,
    target_theorem: str | None = None,
) -> VerifyResult:
    """Bir aday Lean modülünü hedef tipe karşı sesli olarak doğrular.

    Aday modül derlenir (V2), ardından HEDEF TİP bir kernel kilidine bağlanır
    (V3) ve modüldeki tüm bildirimlerin aksiyomları denetlenir (V4).
    """
    t0 = time.perf_counter()
    lean_root = Path(lean_dir).resolve() if lean_dir else DEFAULT_BSD_LEAN_DIR
    info = toolchain_info(lean_root)
    wd = _new_workdir(workdir)
    cand = Path(candidate_path).resolve()
    result = VerifyResult(
        ok=False,
        toolchain=str(info.get("toolchain") or ""),
        mathlib_rev=str(info.get("mathlib_rev") or ""),
    )

    def finish(gate: str | None, reasons: Sequence[str]) -> VerifyResult:
        result.ok = gate is None
        result.failed_gate = gate
        result.reasons = list(reasons)
        result.duration_s = round(time.perf_counter() - t0, 3)
        return result

    if not cand.exists():
        return finish("V2_COMPILE", [f"Aday modül bulunamadı: {cand}"])

    try:
        source = cand.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        return finish("V2_COMPILE", [f"Aday modül okunamadı: {exc}"])

    # ---- V1 -------------------------------------------------------------
    result.gates.append("V1_POLICY_SCAN")
    v1 = policy_scan(source, verified_module_names=_verified_module_names(lean_root))
    if v1:
        return finish("V1_POLICY_SCAN", v1)

    sound = _sound_enabled()
    if not sound:
        result.skipped["V3_TYPE_LOCK"] = "SKIPPED: legacy oracle (BSD_SOUND_ORACLE=0)"
        result.skipped["V4_AXIOM_AUDIT"] = "SKIPPED: legacy oracle (BSD_SOUND_ORACLE=0)"

    # ---- V2 -------------------------------------------------------------
    result.gates.append("V2_COMPILE")
    stem = _unique_stem("C")
    _write(wd / f"{stem}.lean", source)
    ok2, log2 = _run_lean(
        lean_root, wd, f"{stem}.lean", extra_lean_path=[str(wd)], timeout_s=timeout_s,
        olean_out=f"{stem}.olean",
    )
    result.lean_log += log2
    if not ok2:
        return finish("V2_COMPILE", [f"Lean derleme hatası: {stem}.lean"])
    if not (wd / f"{stem}.olean").exists():
        return finish("V2_COMPILE", [f"`.olean` üretilmedi: {stem}.olean"])

    if not sound:
        # Legacy oracle: derleme yeterli. (Mutation kontrolü bu yolun
        # yanlışlıkla kabul ettiği fikstürleri ölçer.)
        return finish(None, ["legacy oracle: yalnız V1 + V2 uygulandı."])

    # ---- V3 -------------------------------------------------------------
    result.gates.append("V3_TYPE_LOCK")
    thms = extract_theorem_names(source)
    if not thms:
        return finish("V3_TYPE_LOCK", ["Aday modülde theorem/lemma bildirimi yok."])
    lock_stem = _unique_stem("L")
    lock_variants = ("plain", "at")
    locked = False
    locked_rhs = ""
    v3_reasons: list[str] = []
    if target_theorem:
        candidates = [target_theorem]
    else:
        candidates = list(reversed(thms))
    for variant in lock_variants:
        for thm in candidates:
            rhs = f"_root_.{thm}" if variant == "plain" else f"@_root_.{thm}"
            lock_src = "\n".join(
                [
                    *TYPE_LOCK_IMPORTS,
                    f"import {stem}",
                    "",
                    "set_option autoImplicit false",
                    "set_option relaxedAutoImplicit false",
                    "",
                    f"example : ({target_type}) := {rhs}",
                    "",
                ]
            )
            _write(wd / f"{lock_stem}.lean", lock_src)
            ok3, log3 = _run_lean(
                lean_root, wd, f"{lock_stem}.lean",
                extra_lean_path=[str(wd)], timeout_s=timeout_s,
                olean_out=f"{lock_stem}.olean",
            )
            result.lean_log += log3
            if ok3:
                locked = True
                result.locked_theorem = thm
                result.lock_variant = variant
                locked_rhs = rhs
                break
            v3_reasons.append(f"[{variant}] `{thm}` hedef tipi kanıtlamıyor.")
        if locked:
            break
    if not locked:
        return finish(
            "V3_TYPE_LOCK",
            v3_reasons or ["Hedef tipe bağlanabilen bir teorem bulunamadı."],
        )

    # ---- V4 -------------------------------------------------------------
    result.gates.append("V4_AXIOM_AUDIT")
    audit_stem = _unique_stem("A")
    _write(
        wd / f"{audit_stem}.lean",
        _audit_source(
            [stem, lock_stem],
            replica=f"theorem __audit_example_replica : ({target_type}) := {locked_rhs}",
        ),
    )
    ok4, log4 = _run_lean(
        lean_root, wd, f"{audit_stem}.lean",
        extra_lean_path=[str(wd)], timeout_s=timeout_s,
    )
    result.lean_log += log4
    if not ok4:
        return finish("V4_AXIOM_AUDIT", ["Aksiyom denetim dosyası derlenemedi."])
    axioms = _parse_axiom_lines(log4)
    result.axioms = axioms
    if not axioms:
        return finish("V4_AXIOM_AUDIT", ["Aksiyom denetimi hiçbir bildirim okumadı."])
    sorry_hits = _sorry_warnings(log2) + _sorry_warnings(log4)
    bad = _unauthorized_axioms(axioms)
    if bad:
        return finish(
            "V4_AXIOM_AUDIT",
            [f"YETKİSİZ AKSİYOM: {item}" for item in bad],
        )
    if sorry_hits:
        return finish(
            "V4_AXIOM_AUDIT",
            ["V4: derleme `sorry` uyarısı üretti: " + "; ".join(sorted(set(sorry_hits))[:5])],
        )

    # ---- V5 (opsiyonel) -------------------------------------------------
    result.gates.append("V5_LEAN4CHECKER")
    v5 = _lean4checker(wd / f"{stem}.olean", lean_root, timeout_s=timeout_s)
    if v5["available"]:
        result.skipped["V5_LEAN4CHECKER"] = "OK"
        if not v5["ok"]:
            return finish("V5_LEAN4CHECKER", [f"lean4checker reddi: {v5['log'][:500]}"])
    else:
        result.skipped["V5_LEAN4CHECKER"] = f"SKIPPED: {v5['reason']}"

    return finish(None, ["Tüm kapılar geçti."])


def verify_module(path: Path | str, *, lean_dir: Path | str | None = None, timeout_s: int = 900) -> VerifyResult:
    """Tek bir Lean modülünü (derleme + tam aksiyom denetimi) doğrular."""
    t0 = time.perf_counter()
    lean_root = Path(lean_dir).resolve() if lean_dir else DEFAULT_BSD_LEAN_DIR
    info = toolchain_info(lean_root)
    src = Path(path).resolve()
    result = VerifyResult(
        ok=False,
        toolchain=str(info.get("toolchain") or ""),
        mathlib_rev=str(info.get("mathlib_rev") or ""),
    )

    def finish(gate: str | None, reasons: Sequence[str]) -> VerifyResult:
        result.ok = gate is None
        result.failed_gate = gate
        result.reasons = list(reasons)
        result.duration_s = round(time.perf_counter() - t0, 3)
        return result

    if not src.exists():
        return finish("V2_COMPILE", [f"Modül bulunamadı: {src}"])
    try:
        source = src.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        return finish("V2_COMPILE", [f"Modül okunamadı: {exc}"])

    result.gates.append("V1_POLICY_SCAN")
    v1 = policy_scan(source, verified_module_names=_verified_module_names(lean_root))
    if v1:
        return finish("V1_POLICY_SCAN", v1)

    wd = _new_workdir(None)
    stem = _unique_stem("M")
    _write(wd / f"{stem}.lean", source)
    result.gates.append("V2_COMPILE")
    ok2, log2 = _run_lean(
        lean_root, wd, f"{stem}.lean", extra_lean_path=[str(wd)], timeout_s=timeout_s,
        olean_out=f"{stem}.olean",
    )
    result.lean_log += log2
    if not ok2:
        return finish("V2_COMPILE", [f"Lean derleme hatası: {src.name}"])
    if not (wd / f"{stem}.olean").exists():
        return finish("V2_COMPILE", [f"`.olean` üretilmedi: {src.name}"])

    if not _sound_enabled():
        result.skipped["V4_AXIOM_AUDIT"] = "SKIPPED: legacy oracle (BSD_SOUND_ORACLE=0)"
        return finish(None, ["legacy oracle: yalnız V1 + V2 uygulandı."])

    result.gates.append("V4_AXIOM_AUDIT")
    audit_stem = _unique_stem("A")
    _write(wd / f"{audit_stem}.lean", _audit_source([stem]))
    ok4, log4 = _run_lean(
        lean_root, wd, f"{audit_stem}.lean", extra_lean_path=[str(wd)], timeout_s=timeout_s,
    )
    result.lean_log += log4
    if not ok4:
        return finish("V4_AXIOM_AUDIT", ["Aksiyom denetim dosyası derlenemedi."])
    axioms = _parse_axiom_lines(log4)
    result.axioms = axioms
    if not axioms:
        return finish("V4_AXIOM_AUDIT", ["Aksiyom denetimi hiçbir bildirim okumadı."])
    bad = _unauthorized_axioms(axioms)
    if bad:
        return finish("V4_AXIOM_AUDIT", [f"YETKİSİZ AKSİYOM: {item}" for item in bad])
    sorry_hits = _sorry_warnings(log2) + _sorry_warnings(log4)
    if sorry_hits:
        return finish("V4_AXIOM_AUDIT", ["V4: derleme `sorry` uyarısı üretti."])
    return finish(None, ["Modül derlendi ve tüm bildirimler beyaz listede."])


def _module_for_theorem(lean_root: Path, theorem_name: str) -> str:
    """`BSD.Core.foo` gibi bir teorem adından import edilebilir modülü bulur."""
    parts = theorem_name.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        mod = ".".join(parts[:cut])
        rel = Path(*mod.split("."))
        if (lean_root / rel).with_suffix(".lean").exists():
            return mod
        if (lean_root / rel / "Core.lean").exists():
            return mod
        if (lean_root / rel).exists():
            return mod
    return ".".join(parts[:-1]) if len(parts) > 1 else theorem_name


def verify_reduction(
    reduction_thm: str,
    child_types: Sequence[str],
    parent_type: str,
    *,
    lean_dir: Path | str | None = None,
    workdir: Path | str | None = None,
    timeout_s: int = 900,
    module_name: str | None = None,
) -> VerifyResult:
    """İndirgeme teoreminin çocuk tiplerini gerçekten birleştirdiğini kernel ile doğrular.

    Denetim dosyası:
        example : (<child1>) → (<child2>) → ... → (<parent>) := <reduction_thm>
    """
    t0 = time.perf_counter()
    lean_root = Path(lean_dir).resolve() if lean_dir else DEFAULT_BSD_LEAN_DIR
    info = toolchain_info(lean_root)
    result = VerifyResult(
        ok=False,
        toolchain=str(info.get("toolchain") or ""),
        mathlib_rev=str(info.get("mathlib_rev") or ""),
    )

    def finish(gate: str | None, reasons: Sequence[str]) -> VerifyResult:
        result.ok = gate is None
        result.failed_gate = gate
        result.reasons = list(reasons)
        result.duration_s = round(time.perf_counter() - t0, 3)
        return result

    kids = [str(t).strip() for t in (child_types or []) if str(t).strip()]
    if len(kids) < 2:
        return finish("V3_TYPE_LOCK", ["İndirgeme en az 2 çocuk tipi gerektirir."])
    if not str(parent_type).strip():
        return finish("V3_TYPE_LOCK", ["Üst tip boş."])

    wd = _new_workdir(workdir)
    module = module_name or _module_for_theorem(lean_root, reduction_thm)
    arrow_chain = " → ".join([f"({t})" for t in kids] + [f"({parent_type})"])
    lock_stem = _unique_stem("R")
    lock_src = "\n".join(
        [
            *TYPE_LOCK_IMPORTS,
            f"import {module}",
            "",
            "set_option autoImplicit false",
            "set_option relaxedAutoImplicit false",
            "",
            f"example : {arrow_chain} := _root_.{reduction_thm}",
            "",
        ]
    )
    _write(wd / f"{lock_stem}.lean", lock_src)
    result.gates.append("V3_TYPE_LOCK")
    ok3, log3 = _run_lean(
        lean_root, wd, f"{lock_stem}.lean", extra_lean_path=[str(wd)], timeout_s=timeout_s,
        olean_out=f"{lock_stem}.olean",
    )
    result.lean_log += log3
    if not ok3:
        return finish(
            "V3_TYPE_LOCK",
            ["reduction_premises eşleşmiyor: indirgeme teoremi çocuk → üst zincirini kanıtlamıyor."],
        )
    result.locked_theorem = reduction_thm
    result.lock_variant = "plain"

    if not _sound_enabled():
        result.skipped["V4_AXIOM_AUDIT"] = "SKIPPED: legacy oracle (BSD_SOUND_ORACLE=0)"
        return finish(None, ["legacy oracle: tip kilidi yapıldı, aksiyom denetimi atlandı."])

    result.gates.append("V4_AXIOM_AUDIT")
    audit_stem = _unique_stem("A")
    _write(
        wd / f"{audit_stem}.lean",
        _audit_source(
            [lock_stem, module],
            replica=f"theorem __audit_example_replica : {arrow_chain} := _root_.{reduction_thm}",
        ),
    )
    ok4, log4 = _run_lean(
        lean_root, wd, f"{audit_stem}.lean", extra_lean_path=[str(wd)], timeout_s=timeout_s,
    )
    result.lean_log += log4
    if not ok4:
        return finish("V4_AXIOM_AUDIT", ["Aksiyom denetim dosyası derlenemedi."])
    axioms = _parse_axiom_lines(log4)
    result.axioms = axioms
    if not axioms:
        return finish("V4_AXIOM_AUDIT", ["Aksiyom denetimi hiçbir bildirim okumadı."])
    bad = _unauthorized_axioms(axioms)
    if bad:
        return finish("V4_AXIOM_AUDIT", [f"YETKİSİZ AKSİYOM: {item}" for item in bad])
    sorry_hits = _sorry_warnings(log3) + _sorry_warnings(log4)
    if sorry_hits:
        return finish("V4_AXIOM_AUDIT", ["V4: derleme `sorry` uyarısı üretti."])
    return finish(None, ["İndirgeme kernel ile doğrulandı."])


# ---------------------------------------------------------------------------
# V5 — lean4checker (opsiyonel)
# ---------------------------------------------------------------------------


def _lean4checker(olean: Path, lean_root: Path, *, timeout_s: int = 900) -> dict[str, Any]:
    """lean4checker olean replay'i — yalnızca lakefile.toml'a dokunmadan çalışabiliyorsa.

    lean4checker kurulu değilse veya çalıştırılamıyorsa SKIPPED döner (fail-closed
    DEĞİL: opsiyonel kapı; V3/V4 zaten kernel tarafından doğruladı).
    """
    binary = shutil.which("lean4checker")
    if not binary:
        cand = Path.home() / ".elan" / "bin" / ("lean4checker.exe" if os.name == "nt" else "lean4checker")
        binary = str(cand) if cand.exists() else ""
    if not binary:
        return {"available": False, "ok": False, "reason": "lean4checker kurulu değil", "log": ""}
    try:
        proc = subprocess.run(
            [binary, str(olean)],
            cwd=str(lean_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "ok": False, "reason": f"lean4checker çalıştırılamadı: {exc}", "log": ""}
    log = (proc.stdout or "") + (proc.stderr or "")
    return {"available": True, "ok": proc.returncode == 0, "reason": "", "log": log}
