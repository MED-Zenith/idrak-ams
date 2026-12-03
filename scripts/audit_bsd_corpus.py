"""scripts/audit_bsd_corpus.py — BSD korpusunun SALT-OKUNUR denetimi.

Dört bölüm:
  A) 34 `BSD/Verified/*.lean` modülünün her biri: derleme + TÜM bildirimler için
     aksiyom denetimi → PASS / FAIL.
  B) CLOSED düğümler: `closed_theorem` / `closed_by` var mı, kernel tip kilidi geçiyor mu.
  C) REDUCED düğümler: `example : child1 → child2 → … → parent := reduction_theorem`
     gerçekten kernel'de geçiyor mu (string karşılaştırma YOK).
  D) Kökten erişilebilirlik: ROOT_WEAK_BSD → child_ids yürüyüşü; yetim modüller.

Hiçbir düğümün statüsü DEĞİŞTİRİLMEZ; yalnızca rapor üretilir.
`BSD/Verified/` ve `reports/bsd_dag/goal_dag.json` dosyalarına dokunulmaz.

Kullanım:
    python scripts/audit_bsd_corpus.py                 # tam denetim + rapor
    python scripts/audit_bsd_corpus.py --baseline      # değişmezlik tabanını yaz
    python scripts/audit_bsd_corpus.py --jobs 6
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any

AMS = Path(__file__).resolve().parents[1]
SRC = AMS / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from reinmann.experiments import bsd_verify  # noqa: E402

LEAN_DIR = AMS / "proofs" / "bsd_v1_lean"
DAG_PATH = AMS / "reports" / "bsd_dag" / "goal_dag.json"
ROOT_NODE = "ROOT_WEAK_BSD"

PINNED_FILES = ("Statement.lean", "Challenge.lean", "lakefile.toml", "lake-manifest.json")


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def pinned_manifest() -> dict[str, str]:
    """Değişmezlik kanıtı: pinli dosyalar + korpus modülleri + DAG."""
    man: dict[str, str] = {}
    for name in PINNED_FILES:
        p = LEAN_DIR / name
        if p.exists():
            man[f"proofs/bsd_v1_lean/{name}"] = sha256_file(p)
    for p in sorted((LEAN_DIR / "BSD" / "Verified").glob("*.lean")):
        man[f"proofs/bsd_v1_lean/BSD/Verified/{p.name}"] = sha256_file(p)
    if DAG_PATH.exists():
        man["reports/bsd_dag/goal_dag.json"] = sha256_file(DAG_PATH)
    return man


def module_path(module_name: str) -> Path:
    return LEAN_DIR / Path(*module_name.split(".")).with_suffix(".lean")


def _ok(result: bsd_verify.VerifyResult) -> bool:
    return bool(result.ok)


# ---------------------------------------------------------------------------
# A) Korpus modülleri
# ---------------------------------------------------------------------------


def audit_modules(modules: list[str], jobs: int) -> list[dict[str, Any]]:
    def one(mod: str) -> dict[str, Any]:
        path = module_path(mod)
        if not path.exists():
            return {
                "module": mod,
                "status": "FAIL",
                "failed_gate": "MISSING_FILE",
                "reasons": [f"Modül dosyası yok: {path}"],
                "axioms": {},
            }
        res = bsd_verify.verify_module(path, lean_dir=LEAN_DIR)
        return {
            "module": mod,
            "status": "PASS" if _ok(res) else "FAIL",
            "failed_gate": res.failed_gate,
            "reasons": res.reasons[:6],
            "declared_count": len(res.axioms),
            "axioms": {k: v for k, v in res.axioms.items()},
            "duration_s": res.duration_s,
            "skipped": res.skipped,
        }

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(one, modules))


# ---------------------------------------------------------------------------
# B) CLOSED düğümler
# ---------------------------------------------------------------------------


def audit_closed(nodes: dict[str, Any], jobs: int) -> list[dict[str, Any]]:
    closed_ids = [nid for nid, n in nodes.items() if n.get("status") == "CLOSED"]

    def one(nid: str) -> dict[str, Any]:
        n = nodes[nid]
        mod = str(n.get("closed_by") or "")
        thm = str(n.get("closed_theorem") or "")
        reasons: list[str] = []
        if not mod:
            reasons.append("closed_by boş.")
        if not thm:
            reasons.append("closed_theorem boş.")
        path = module_path(mod) if mod else None
        if path is None or not path.exists():
            reasons.append(f"closed_by modülü bulunamadı: {mod}")
            return {
                "node_id": nid,
                "status": "FAIL",
                "failed_gate": "MISSING_FILE",
                "reasons": reasons,
                "closed_by": mod,
                "closed_theorem": thm,
            }
        # Teorem gerçekten modülde tanımlı mı?
        decls = bsd_verify.extract_declarations(path.read_text(encoding="utf-8"))
        names = {d["full_name"] for d in decls}
        if thm not in names:
            reasons.append(f"`{thm}` modülde tanımlı değil (bulunanlar: {sorted(names)[:6]}).")
        res = bsd_verify.verify_candidate(
            candidate_path=path,
            target_type=str(n.get("lean_type") or ""),
            workdir=None,
            lean_dir=LEAN_DIR,
            target_theorem=thm or None,
        )
        if not res.ok:
            reasons.extend(res.reasons[:6])
        return {
            "node_id": nid,
            "status": "PASS" if (res.ok and not reasons) else "FAIL",
            "failed_gate": res.failed_gate,
            "reasons": reasons,
            "closed_by": mod,
            "closed_theorem": thm,
            "locked_theorem": res.locked_theorem,
            "lock_variant": res.lock_variant,
            "duration_s": res.duration_s,
        }

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(one, closed_ids))


# ---------------------------------------------------------------------------
# C) REDUCED düğümler
# ---------------------------------------------------------------------------


def audit_reduced(nodes: dict[str, Any], jobs: int) -> list[dict[str, Any]]:
    reduced_ids = [nid for nid, n in nodes.items() if n.get("status") == "REDUCED"]

    def one(nid: str) -> dict[str, Any]:
        n = nodes[nid]
        thm = str(n.get("reduction_theorem") or "")
        premises = [str(p) for p in (n.get("reduction_premises") or [])]
        parent = str(n.get("lean_type") or "")
        if not thm or len(premises) < 2:
            return {
                "node_id": nid,
                "status": "MISMATCH",
                "failed_gate": "INCOMPLETE_REDUCTION_SPEC",
                "reasons": ["reduction_theorem veya reduction_premises eksik."],
                "reduction_theorem": thm,
                "child_count": len(premises),
            }
        module = str(n.get("reduction_module") or "").strip()
        res = bsd_verify.verify_reduction(
            thm, premises, parent, lean_dir=LEAN_DIR, module_name=module or None
        )
        kernel_checked = bool(res.ok)
        if kernel_checked:
            reasons: list[str] = []
        elif res.failed_gate == "V3_TYPE_LOCK":
            reasons = ["reduction_premises eşleşmiyor."]
        else:
            reasons = list(res.reasons[:4]) or ["reduction doğrulaması başarısız."]
        return {
            "node_id": nid,
            "status": "KERNEL_CHECKED" if kernel_checked else "MISMATCH",
            "failed_gate": res.failed_gate,
            "reasons": reasons + ([] if kernel_checked else list(res.reasons[:2])),
            "reduction_theorem": thm,
            "reduction_module": n.get("reduction_module", ""),
            "child_count": len(premises),
            "duration_s": res.duration_s,
        }

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(one, reduced_ids))


# ---------------------------------------------------------------------------
# D) Kökten erişilebilirlik
# ---------------------------------------------------------------------------


def reachability(nodes: dict[str, Any]) -> dict[str, Any]:
    reachable: set[str] = set()
    stack = [ROOT_NODE]
    while stack:
        cur = stack.pop()
        if cur in reachable or cur not in nodes:
            continue
        reachable.add(cur)
        for child in nodes[cur].get("child_ids") or []:
            stack.append(str(child))
    # Modül -> düğüm eşlemesi
    module_to_nodes: dict[str, list[str]] = {}
    for nid, n in nodes.items():
        for key in ("closed_by", "reduction_module"):
            mod = str(n.get(key) or "")
            if mod:
                module_to_nodes.setdefault(mod, []).append(nid)
    verified_modules = sorted(
        f"BSD.Verified.{p.stem}" for p in (LEAN_DIR / "BSD" / "Verified").glob("*.lean")
    )
    on_root: list[str] = []
    orphans: list[str] = []
    for mod in verified_modules:
        owners = module_to_nodes.get(mod, [])
        if any(o in reachable for o in owners):
            on_root.append(mod)
        else:
            orphans.append(mod)
    closed_ids = [nid for nid, n in nodes.items() if n.get("status") == "CLOSED"]
    closed_reachable = [nid for nid in closed_ids if nid in reachable]
    closed_orphans = [nid for nid in closed_ids if nid not in reachable]
    return {
        "root": ROOT_NODE,
        "reachable_node_count": len(reachable),
        "total_node_count": len(nodes),
        "reachable_node_ids": sorted(reachable),
        "verified_modules_total": len(verified_modules),
        "verified_modules_on_root_path": len(on_root),
        "verified_modules_on_root_path_ids": on_root,
        "orphan_modules": orphans,
        "orphan_modules_count": len(orphans),
        "closed_nodes_total": len(closed_ids),
        "closed_nodes_on_root_path": len(closed_reachable),
        "closed_nodes_on_root_path_ids": closed_reachable,
        "closed_nodes_orphans": closed_orphans,
    }


# ---------------------------------------------------------------------------
# Rapor
# ---------------------------------------------------------------------------


def render_markdown(report: dict[str, Any]) -> str:
    a = report["modules"]
    b = report["closed_nodes"]
    c = report["reduced_nodes"]
    d = report["reachability"]
    pm = report["pinned_manifest"]
    base = report.get("baseline_comparison") or {}
    lines: list[str] = []
    w = lines.append
    w("# BSD Korpus Denetimi — Salt-Okunur")
    w("")
    w(f"- Tarih: {report['generated_at']}")
    w(f"- Lean toolchain: `{report['toolchain']}`")
    w(f"- Mathlib rev: `{report['mathlib_rev']}`")
    w(f"- Denetim süresi: {report['duration_s']} sn")
    w(f"- Kaynak: `reports/bsd_dag/goal_dag.json` ({report['dag_node_count']} düğüm)")
    w("")
    w("> Bu denetim **salt-okunur**dur: hiçbir düğüm statüsü değiştirilmemiş,")
    w("> `BSD/Verified/` ve `goal_dag.json` dosyalarına dokunulmamıştır.")
    w("")
    w("## A) Korpus modülleri (BSD/Verified/*.lean)")
    w("")
    apass = sum(1 for m in a if m["status"] == "PASS")
    afail = len(a) - apass
    w(f"**{apass} PASS / {afail} FAIL** (toplam {len(a)})")
    w("")
    if afail:
        w("| Modül | Kapı | Gerekçe |")
        w("| --- | --- | --- |")
        for m in a:
            if m["status"] != "PASS":
                w(f"| `{m['module']}` | {m.get('failed_gate') or '-'} | {' '.join(m.get('reasons') or [])[:200]} |")
        w("")
    w("## B) CLOSED düğümler (kernel tip kilidi)")
    w("")
    bpass = sum(1 for x in b if x["status"] == "PASS")
    w(f"**{bpass} / {len(b)} CLOSED düğüm kernel ile doğrulandı.**")
    w("")
    w("| Düğüm | Modül | Teorem | Durum |")
    w("| --- | --- | --- | --- |")
    for x in b:
        w(f"| `{x['node_id']}` | `{x.get('closed_by')}` | `{x.get('closed_theorem')}` | {x['status']} |")
    w("")
    w("## C) REDUCED düğümler (kernel indirgeme denetimi)")
    w("")
    ckc = sum(1 for x in c if x["status"] == "KERNEL_CHECKED")
    cmis = len(c) - ckc
    w(f"**{ckc} kernel-checked / {cmis} mismatch** (toplam {len(c)})")
    w("")
    w("| Düğüm | İndirgeme teoremi | Çocuk | Durum |")
    w("| --- | --- | --- | --- |")
    for x in c:
        w(f"| `{x['node_id']}` | `{x.get('reduction_theorem')}` | {x.get('child_count')} | {x['status']} |")
    w("")
    w("## D) Kökten erişilebilirlik")
    w("")
    w(f"- `{d['root']}` yürüyüşünde erişilen düğüm: {d['reachable_node_count']} / {d['total_node_count']}")
    w(f"- Kök yolunda olan korpus modülü: **{d['verified_modules_on_root_path']} / {d['verified_modules_total']}**")
    w(f"- Kök yolunda olan CLOSED düğüm: **{d['closed_nodes_on_root_path']} / {d['closed_nodes_total']}**")
    w(f"- Yetim (kök yolunda olmayan) modül: **{d['orphan_modules_count']}**")
    if d["orphan_modules"]:
        w("")
        for mod in d["orphan_modules"]:
            w(f"  - `{mod}`")
    if d["closed_nodes_orphans"]:
        w("")
        w("Yetim CLOSED düğümler:")
        for nid in d["closed_nodes_orphans"]:
            w(f"  - `{nid}`")
    w("")
    w("## Doğrulanamayanlar / dürüst sınırlar")
    w("")
    for item in report.get("limitations") or []:
        w(f"- {item}")
    w("")
    w("## Değişmezlik kanıtı (SHA-256)")
    w("")
    if base.get("status") == "compared":
        w(f"- Taban manifesti: `{base.get('baseline_path')}`")
        w(f"- Karşılaştırma: **{base.get('summary')}**")
        w("")
        w("| Dosya | Önce (baseline) | Sonra (denetim sonrası) | Durum |")
        w("| --- | --- | --- | --- |")
        for row in base.get("rows", []):
            w(f"| `{row['path']}` | `{row['before'][:16]}…` | `{row['after'][:16]}…` | {row['status']} |")
    elif base.get("status") == "no_baseline":
        w("- Taban manifesti yok; yalnız denetim sonrası hash'ler aşağıda.")
        w("")
        for path, digest in pm.items():
            w(f"- `{path}`: `{digest}`")
    else:
        w(f"- {base.get('summary', 'karşılaştırma yapılmadı')}")
    w("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="BSD korpus salt-okunur denetimi")
    ap.add_argument("--out", default=None, help="çıktı dizini (varsayılan reports/audit/<tarih>)")
    ap.add_argument(
        "--jobs",
        type=int,
        default=2,
        help="paralel Lean işi sayısı (NOT: OneDrive üzerinde olean okuma "
        "eşzamanlılığı 2 ile sınırlıdır; daha fazlası geçici I/O hatası verir)",
    )
    ap.add_argument("--baseline", action="store_true", help="yalnız değişmezlik tabanını yaz")
    ap.add_argument(
        "--only",
        choices=("all", "modules", "closed", "reduced"),
        default="all",
        help="yalnız belirli bölümü yeniden hesapla (diğerleri mevcut audit.json'dan alınır)",
    )
    ap.add_argument("--limitations", action="append", default=None, help="rapora eklenecek sınır notu")
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    today = date.today().isoformat()
    out_dir = Path(args.out) if args.out else (AMS / "reports" / "audit" / today)
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = pinned_manifest()
    baseline_path = out_dir / "pinned_manifest_baseline.json"
    if args.baseline:
        baseline_path.write_text(
            json.dumps({"generated_at": datetime.now().isoformat(), "files": manifest},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[baseline] {baseline_path} yazıldı ({len(manifest)} dosya)")
        return 0

    dag = json.loads(DAG_PATH.read_text(encoding="utf-8"))
    nodes = dag["nodes"]
    modules = sorted(f"BSD.Verified.{p.stem}" for p in (LEAN_DIR / "BSD" / "Verified").glob("*.lean"))

    audit_path = out_dir / "audit.json"
    existing: dict[str, Any] = {}
    if args.only != "all" and audit_path.exists():
        existing = json.loads(audit_path.read_text(encoding="utf-8"))

    if args.only in ("all", "modules"):
        print(f"[audit] modüller: {len(modules)}")
        a_res = audit_modules(modules, args.jobs)
    else:
        a_res = existing.get("modules", [])
    if args.only in ("all", "closed"):
        print("[audit] CLOSED düğümler")
        b_res = audit_closed(nodes, args.jobs)
    else:
        b_res = existing.get("closed_nodes", [])
    if args.only in ("all", "reduced"):
        print("[audit] REDUCED düğümler")
        c_res = audit_reduced(nodes, args.jobs)
    else:
        c_res = existing.get("reduced_nodes", [])
    d_res = reachability(nodes)

    info = bsd_verify.toolchain_info(LEAN_DIR)
    comparison: dict[str, Any] = {"status": "no_baseline"}
    if baseline_path.exists():
        base = json.loads(baseline_path.read_text(encoding="utf-8"))
        before = base.get("files", {})
        rows = []
        changed = 0
        for path, after in sorted(manifest.items()):
            b = before.get(path)
            if b is None:
                status = "YENİ"
                changed += 1
            elif b != after:
                status = "DEĞİŞTİ"
                changed += 1
            else:
                status = "AYNI"
            rows.append({"path": path, "before": b or "", "after": after, "status": status})
        for path, b in sorted(before.items()):
            if path not in manifest:
                rows.append({"path": path, "before": b, "after": "", "status": "SİLİNDİ"})
                changed += 1
        comparison = {
            "status": "compared",
            "baseline_path": str(baseline_path),
            "changed_count": changed,
            "summary": (
                f"{changed} dosya değişti / {len(manifest)} dosya denetlendi"
                if changed else f"0 değişiklik — {len(manifest)} dosya birebir aynı"
            ),
            "rows": rows,
        }

    report: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(),
        "duration_s": round(time.perf_counter() - t0, 1),
        "toolchain": info.get("toolchain", ""),
        "mathlib_rev": info.get("mathlib_rev", ""),
        "dag_path": str(DAG_PATH),
        "dag_node_count": len(nodes),
        "modules": a_res,
        "closed_nodes": b_res,
        "reduced_nodes": c_res,
        "reachability": d_res,
        "pinned_manifest": manifest,
        "baseline_comparison": comparison,
        "limitations": args.limitations or existing.get("limitations", []),
    }
    (out_dir / "audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "AUDIT.md").write_text(render_markdown(report), encoding="utf-8")
    print(f"[audit] yazıldı: {out_dir / 'audit.json'}")
    print(f"[audit] yazıldı: {out_dir / 'AUDIT.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
