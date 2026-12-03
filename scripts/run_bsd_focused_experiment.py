"""
scripts/run_bsd_focused_experiment.py — TEK DÜĞÜM ÖLÇÜM KOŞUCU.

Amaç: "Motor çeviri yapabiliyor mu?" sorusunu ölçmek. Üretim DAG'ı kirletmeden,
tek bir hedef düğüm üzerinde izole (sandbox) bir koşu yapılır ve şunlar raporlanır:

  - kaç denemede kabul edildi (accepted),
  - toplam token (prompt + completion),
  - her turun hangi kapıda reddedildi (rejection_code),
  - prompt'a giren Mathlib ipuçlarında HEDEF lemma'nın (örn.
    `meromorphicOrderAt_eq_int_iff`) var olup olmadığı ve kaçıncı sırada olduğu.

Tasarım notları:
  * Üretim `goal_dag.json` DEĞİŞTİRİLMEZ; sandbox kopyası üzerinde çalışılır
    (düğümün attempts/failed_attempts/stale_failures sıfırlanır → "sıfır noktası"
    ölçülür).
  * Lean kanıtı gerçek kernel'e gider: kabul edilen kod `BSD/Verified/` altına
    gerçekten yazılır (yani kabul edilirse sonuç yaşanabilir bir artefakttır).
  * Mathlib indeksi tekrar kurulmaz; mevcut `mathlib_index.sqlite` kullanılır.
"""
from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from reinmann.experiments.bsd_explorer import BSDResearchJournal, BSDZeroEscapeExplorer
from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
from reinmann.experiments.bsd_kernel_engine import BSDKernelSubmissionWall
from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch
from reinmann.experiments.bsd_proof_dag import BSDProofDAG
from reinmann.knowledge.bsd_knowledge import BSDKnowledgeStore
from reinmann.llm.registry import Registry
from reinmann.verify.process_guard import atomic_write_text_safe

logger = logging.getLogger("reinmann.bsd_experiment")

DEFAULT_NODE = "ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP"


def _parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="BSD motoru — tek düğüm ölçüm koşucusu")
    ap.add_argument("--node-id", default=DEFAULT_NODE)
    ap.add_argument("--max-attempts", type=int, default=3)
    ap.add_argument("--max-turns", type=int, default=5)
    ap.add_argument("--out", default="")
    ap.add_argument("--model-slot", default="", help="Model slotu (bos = R:MATHEMATICIAN varsayılan zinciri)")
    ap.add_argument("--repair-slot", default="explabs-deepseek-v4.1-flash-free")
    ap.add_argument("--hint-limit", type=int, default=16)
    ap.add_argument(
        "--human-hint",
        default="",
        help="Dugumun human_hint alanini SANDBOX icinde degistirir (operator verisi; uretim DAG'i degismez).",
    )
    ap.add_argument(
        "--human-hint-file",
        default="",
        help="human_hint metnini dosyadan okur (uzun ipuclari icin).",
    )
    ap.add_argument("--keep-sandbox", action="store_true")
    return ap.parse_args()


def _build_model_chain(slot: str) -> tuple[Any, Any, Any]:
    """Ana model + onarım modeli + hakem modeli.

    Roller `src/reinmann/llm/roles.yaml` üzerinden çözülür; yedek (fallback)
    zincirleri rollerin kendi tanımındadır. `--primary-slot` verilirse ana model
    olarak TEK o slot kullanılır (fallback'siz) — "motor yeteneği" ile
    "sağlayıcı kotası" ayrımını ölçmek içindir.
    """
    reg = Registry()
    primary = reg.model("R:MATHEMATICIAN")
    if slot and slot != "auto":
        direct = reg.slot_model(slot)
        if direct is not None:
            primary = direct
    repair = reg.model("R:PROOF_ENGINEER")
    referee = reg.model("R:SKEPTIC")
    if primary is None or repair is None:
        raise RuntimeError("Model zinciri kurulamadı (roles.yaml / MANIFEST.yaml kontrol et)")
    return primary, repair, referee


def _reset_node(dag_raw: dict[str, Any], node_id: str) -> dict[str, Any] | None:
    """Sandbox DAG'da hedef düğümü sıfır noktasına getirir."""
    nodes = dag_raw.get("nodes")
    if not isinstance(nodes, dict):
        return None
    node = nodes.get(node_id)
    if not isinstance(node, dict):
        return None
    node["attempts"] = 0
    node["failed_attempts"] = 0
    node["stale_failures"] = 0
    node["last_rejection"] = ""
    node["best_partial_draft"] = None
    node["status"] = "OPEN"
    node["closed_by"] = ""
    node["closed_theorem"] = ""
    node["reduction_theorem"] = ""
    node["reduction_module"] = ""
    node["reduction_premises"] = []
    node["child_ids"] = []
    node["notes"] = list(node.get("notes") or []) + ["[EXPERIMENT] sandbox: node reset to zero point"]
    return node

def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s [%(name)s]: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out) if args.out else (ROOT / "reports" / "bsd_experiment" / stamp)
    out_dir.mkdir(parents=True, exist_ok=True)

    l_dir = ROOT / "proofs" / "bsd_v1_lean"
    prod_dag = ROOT / "reports" / "bsd_dag" / "goal_dag.json"
    prod_index = ROOT / "reports" / "bsd_dag" / "mathlib_index.sqlite"

    # --- sandbox DAG ------------------------------------------------------
    dag_raw = json.loads(prod_dag.read_text(encoding="utf-8-sig"))
    dag_raw = copy.deepcopy(dag_raw)
    reset_node = _reset_node(dag_raw, args.node_id)
    if reset_node is None:
        logger.error("Düğüm bulunamadı: %s", args.node_id)
        return 2
    hint_text = args.human_hint
    if args.human_hint_file:
        hint_text = Path(args.human_hint_file).read_text(encoding="utf-8").strip()
    if hint_text:
        # OPERATOR VERISI: ipucu yalnizca SANDBOX kopyasinda degisir; uretim
        # `goal_dag.json` degismez. Boylece "dogru rota verilmis motor" ile
        # "ipucsuz motor" olcumleri ayirt edilebilir.
        reset_node["human_hint"] = hint_text
        logger.info("Sandbox human_hint degistirildi (%d karakter)", len(hint_text))
    sb_dag_path = out_dir / "goal_dag.json"
    atomic_write_text_safe(sb_dag_path, json.dumps(dag_raw, ensure_ascii=False, indent=2))

    node_lean_type = str(reset_node.get("lean_type") or "")
    node_title = str(reset_node.get("title") or "")

    # --- Mathlib arama (ipucu havuzu ölçümü) -------------------------------
    searcher = BSDMathlibSearch(l_dir, prod_index)
    hint_hits: list[dict[str, Any]] = []
    hint_error = ""
    try:
        raw_hits = searcher.lookup_for_target_type(node_lean_type, node_title, limit=args.hint_limit)
        hint_hits = [
            {"rank": i + 1, "module": h.get("module", ""), "name": h.get("full_name", ""), "source": h.get("source", "")}
            for i, h in enumerate(raw_hits)
        ]
    except Exception as exc:  # noqa: BLE001
        hint_error = f"{type(exc).__name__}: {exc}"
        logger.warning("Mathlib ipucu havuzu alınamadı: %s", hint_error)

    # --- bileşenler --------------------------------------------------------
    wall = BSDKernelSubmissionWall(lean_dir=l_dir, reports_dir=out_dir / "kernel")
    dag = BSDProofDAG(sb_dag_path)
    journal = BSDResearchJournal(out_dir, latest_filename="latest_activity.json")
    knowledge = BSDKnowledgeStore(uploads_dir=ROOT / "data" / "bsd_uploads")
    idea_lab = BSDIdeaLab(out_dir / "idea_lab.json")
    try:
        import shutil

        prod_idea = ROOT / "reports" / "bsd_dag" / "idea_lab.json"
        if prod_idea.exists():
            shutil.copyfile(prod_idea, out_dir / "idea_lab.json")
    except Exception as exc:  # noqa: BLE001
        logger.warning("idea_lab kopyalanamadı: %s", exc)

    primary, repair, referee = _build_model_chain(args.model_slot)
    explorer = BSDZeroEscapeExplorer(
        wall,
        dag,
        journal,
        knowledge,
        idea_lab=idea_lab,
        mathlib_search=searcher,
        enable_idea_synthesis=False,
    )

    logger.info("DENEY | düğüm=%s | deneme=%s | tur=%s | kutu=%s", args.node_id, args.max_attempts, args.max_turns, out_dir)
    logger.info("Mathlib ipucu havuzu: %d sonuç (hedef lemma araması)", len(hint_hits))

    attempts_log: list[dict[str, Any]] = []
    t_start = time.perf_counter()
    accepted = False
    total_tokens = 0
    promoted_module = ""
    chosen_theorem = ""

    for i in range(1, max(1, args.max_attempts) + 1):
        aid = f"EXPT_W0001_A{i:05d}"
        dag.reload()
        node = dag.get_node(args.node_id)
        logger.info("--- Deneme %d/%d (%s) | node.attempts=%s ---", i, args.max_attempts, aid, getattr(node, "attempts", "?"))
        res = explorer.run_node_attempt(
            primary,
            attempt_id=aid,
            node_id=args.node_id,
            max_turns=args.max_turns,
            thinking_mode="auto",
            repair_model=repair,
            referee_model=referee,
            on_progress=lambda m: logger.info("    %s", m),
        )
        total_tokens += int(res.get("total_tokens") or 0)
        attempts_log.append(
            {
                "attempt_id": aid,
                "turns_used": res.get("turns_used"),
                "accepted": bool(res.get("accepted")),
                "stage_reached": res.get("stage_reached"),
                "rejection_code": res.get("rejection_code"),
                "rejection_detail": (res.get("rejection_detail") or "")[:800],
                "served_model": res.get("served_model"),
                "total_tokens": res.get("total_tokens"),
                "prompt_tokens": res.get("prompt_tokens"),
                "completion_tokens": res.get("completion_tokens"),
                "duration_s": res.get("duration_s"),
                "promoted_module": res.get("promoted_module"),
                "chosen_theorem": res.get("chosen_theorem"),
                "turn_codes": [
                    {
                        "turn": t.get("turn"),
                        "stage": t.get("stage"),
                        "rejection_code": t.get("rejection_code"),
                        "tokens": t.get("total_tokens"),
                        "duration_s": t.get("duration_s"),
                    }
                    for t in (res.get("turn_history") or [])
                ],
                "lean_code_excerpt": (res.get("lean_code_excerpt") or "")[:2500],
            }
        )
        logger.info(
            "    Sonuc: accepted=%s stage=%s code=%s tokens=%s sure=%.1fs",
            res.get("accepted"),
            res.get("stage_reached"),
            res.get("rejection_code"),
            res.get("total_tokens"),
            float(res.get("duration_s") or 0.0),
        )
        if res.get("accepted"):
            accepted = True
            promoted_module = str(res.get("promoted_module") or "")
            chosen_theorem = str(res.get("chosen_theorem") or "")
            break

    elapsed = round(time.perf_counter() - t_start, 1)
    report = {
        "experiment": "bsd_focused_single_node",
        "started_at": stamp,
        "node_id": args.node_id,
        "node_title": node_title,
        "node_lean_type": node_lean_type,
        "node_zero_point_reset": True,
        "max_attempts": args.max_attempts,
        "max_turns": args.max_turns,
        "model_chain": {
            "primary": str(getattr(primary, "model_id", "") or ""),
            "repair": str(getattr(repair, "model_id", "") or ""),
            "referee": str(getattr(referee, "model_id", "") or ""),
        },
        "mathlib_hint_pool": {
            "limit": args.hint_limit,
            "error": hint_error,
            "count": len(hint_hits),
            "hits": hint_hits,
            "contains_meromorphic_order_lemma": any(
                "meromorphicOrderAt_eq_int_iff" in str(h.get("name")) for h in hint_hits
            ),
        },
        "attempts": attempts_log,
        "accepted": accepted,
        "attempts_used": len(attempts_log),
        "total_tokens": total_tokens,
        "elapsed_s": elapsed,
        "promoted_module": promoted_module,
        "chosen_theorem": chosen_theorem,
        "verified_modules_after": len(wall.verified_modules()),
        "sandbox_dir": str(out_dir),
    }
    atomic_write_text_safe(out_dir / "experiment_result.json", json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
