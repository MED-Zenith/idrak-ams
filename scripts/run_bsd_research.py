"""
scripts/run_bsd_research.py — 7/24 Zero-Escape BSD Otonom Araştırma Koşucusu.

Her dalgada:
  - `reports/bsd_dag/runner_config.json` ayarlarını canlı okur (Web UI'dan model/tur değişimi anında etkin).
  - `data/bsd_uploads/` kullanıcı belgelerini canlı yeniden tarar (çalışırken yüklenen dosyalar anında görülür).
  - Açık düğümleri adil sırayla (asla kalıcı BEKLEME kilidi olmadan) seçer ve çok turlu
    `BSDZeroEscapeExplorer` ile Lean 4.33.1 kernel duvarına karşı saldırır / doğrulanmış indirgeme üretir.
  - Her dalga sonunda Kernel Modus Ponens yayılımı (`dag.propagate(wall)`) çalıştırır.
  - Kök Milenyum hedefi (`ROOT_WEAK_BSD` veya `ROOT_STRONG_BSD`) kapanırsa `EXIT CODE 42` ile temiz durur.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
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

from reinmann.experiments.bsd_blueprint import BSDBlueprint
from reinmann.experiments.bsd_explorer import BSDResearchJournal, BSDZeroEscapeExplorer
from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
from reinmann.experiments.bsd_kernel_engine import BSDKernelSubmissionWall
from reinmann.experiments.bsd_literature_scout import BSDLiteratureScout
from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch
from reinmann.experiments.bsd_proof_dag import BSDProofDAG
from reinmann.experiments.p_vs_np_v6_kernel_engine import StatementTamperError
from reinmann.knowledge.bsd_knowledge import BSDKnowledgeStore
from reinmann.llm.providers.fallback import FallbackModel
from reinmann.llm.registry import Registry
from reinmann.verify.process_guard import atomic_write_text_safe

BREAKTHROUGH_EXIT_CODE = 42
logger = logging.getLogger("reinmann.bsd_runner")

_STOP_REQUESTED = False


def _handle_signal(_signum: int, _frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True
    logger.info("Durdurma sinyali alindi; mevcut adim bitince temiz cikilacak.")


def _load_runtime_config(reports_dir: Path) -> dict[str, Any]:
    cfg_path = reports_dir / "runner_config.json"
    cfg: dict[str, Any] = {
        "model_slot": "auto",
        "repair_slot": "explabs-deepseek-v4.1-flash-free",
        "max_turns": 5,
        "wave_pause_s": 20,
        "thinking_mode": "auto",
        "higher_rank_focus": True,
    }
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    return cfg


def _build_chain_for_slot(reg: Registry, primary_slot: str, fallback_slots: list[str]) -> Any:
    primary = reg._create_from_slot(primary_slot)
    if primary is None:
        return reg.model("R:MATHEMATICIAN")
    fbs = [s for s in fallback_slots if s and s != primary_slot]
    sec = None
    for fb in reversed(fbs):
        fm = reg._create_from_slot(fb)
        if fm is None:
            continue
        sec = fm if sec is None else FallbackModel(fm, sec, fb, "chain")
    if sec is None:
        return primary
    return FallbackModel(primary, sec, primary_slot, " -> ".join(fbs))


_ATTEMPT_COUNTER_RE = re.compile(r"BSD_W(\d+)_A(\d+)")


def _recover_wave_attempt_counters(
    state_path: Path,
    reports_dir: Path,
    lean_dir: Path,
    *,
    attempt_prefix: str = "BSD",
) -> tuple[int, int]:
    """Recovers monotonic `(wave_idx, attempt_idx)` high-water marks across
    `runner_state.json`, `research_journal.jsonl`, `latest_activity.json`,
    `goal_dag.json`, and `BSD/Verified/*.lean` + `index.json` so restarts/crashes
    NEVER collide with prior attempt IDs or verified Lean namespaces."""
    max_w = 0
    max_a = 0
    pat = (
        _ATTEMPT_COUNTER_RE
        if attempt_prefix == "BSD"
        else re.compile(rf"\b{re.escape(attempt_prefix)}_W(\d+)_A(\d+)")
    )

    def _scan_text(text: str) -> None:
        nonlocal max_w, max_a
        for m in pat.finditer(text or ""):
            w = int(m.group(1))
            a = int(m.group(2))
            if w > max_w:
                max_w = w
            if a > max_a:
                max_a = a

    if state_path.exists():
        try:
            raw_st = state_path.read_text(encoding="utf-8-sig")
            st = json.loads(raw_st)
            if isinstance(st, dict):
                max_w = max(max_w, int(st.get("wave_idx", 0) or 0))
                max_a = max(max_a, int(st.get("attempt_idx", 0) or 0))
            _scan_text(raw_st)
        except Exception:
            pass

    for fname in ("research_journal.jsonl", "latest_activity.json", "goal_dag.json"):
        p = Path(reports_dir) / fname
        if p.exists():
            try:
                _scan_text(p.read_text(encoding="utf-8-sig", errors="replace"))
            except OSError:
                pass

    verified_dir = Path(lean_dir) / "BSD" / "Verified"
    if verified_dir.exists():
        idx_file = verified_dir / "index.json"
        if idx_file.exists():
            try:
                _scan_text(idx_file.read_text(encoding="utf-8-sig", errors="replace"))
            except OSError:
                pass
        for lf in verified_dir.glob("*.lean"):
            _scan_text(lf.name)
            try:
                _scan_text(lf.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass

    return max_w, max_a


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return str(pid) in (out.stdout or "")
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _resolve_models(
    cfg: dict[str, Any],
    *,
    strict_fallbacks: list[str] | None = None,
    referee_slot_override: str | None = None,
) -> tuple[Any, Any, Any]:
    reg = Registry()
    default_fallbacks = [
        "kimi-k3.1-pro",
        "explabs-ergo-1.0-free",
        "explabs-gpt-6-luna-free",
        "gemini-4-hydrogen",
        "explabs-deepseek-v4.1-flash-free",
        "gemini-3.8-flash",
        "gonka-glm-5.3-flash",
        "kilo-auto-free",
        "or-ernie-5.5-flash-free",
        "gemini-2.5-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "mistral-large-4-1t-a52b",
        "nemotron-550b",
        "nemotron-3.5-super-vl",
        "step-5-preview",
        "gemini-3.5-flash-lite",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
        "gemini-3.1-flash-lite",
        "or-nemotron-120b-free",
        "or-flint-v1-free",
        "or-openrouter-free",
    ]
    slot = str(cfg.get("model_slot") or "auto").strip()
    if strict_fallbacks is not None:
        p_slot = slot if (slot and slot != "auto") else strict_fallbacks[0]
        primary = _build_chain_for_slot(reg, p_slot, strict_fallbacks)
    elif not slot or slot == "auto":
        primary = reg.model("R:MATHEMATICIAN")
    else:
        primary = _build_chain_for_slot(reg, slot, default_fallbacks)

    rep_slot = str(cfg.get("repair_slot") or "explabs-deepseek-v4.1-flash-free").strip()
    repair_fallbacks = [
        "explabs-deepseek-v4.1-flash-free",
        "explabs-ergo-1.0-free",
        "gemini-3.8-flash",
        "explabs-gpt-6-luna-free",
        "gonka-glm-5.3-flash",
        "kilo-auto-free",
        "gemini-2.5-flash",
        "or-ernie-5.5-flash-free",
        "gemini-3.7-flash",
        "nemotron-550b",
        "mistral-large-4-1t-a52b",
        "nemotron-3.5-super-vl",
        "step-5-preview",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemma-4-26b-a4b-it",
        "or-nemotron-120b-free",
        "or-flint-v1-free",
        "or-openrouter-free",
    ]
    if strict_fallbacks is not None:
        r_slot = rep_slot if (rep_slot and rep_slot != "auto") else strict_fallbacks[0]
        repair = _build_chain_for_slot(reg, r_slot, strict_fallbacks)
    else:
        repair = _build_chain_for_slot(reg, rep_slot, repair_fallbacks)

    if referee_slot_override:
        ref_fbs = strict_fallbacks if strict_fallbacks is not None else default_fallbacks
        referee = _build_chain_for_slot(reg, referee_slot_override, ref_fbs)
    elif strict_fallbacks is not None:
        referee = _build_chain_for_slot(reg, strict_fallbacks[0], strict_fallbacks)
    else:
        referee = reg.model("R:SKEPTIC")
    return primary, repair, referee


def run_bsd_research_loop(
    *,
    max_waves: int = 0,
    lean_dir: Path | None = None,
    reports_dir: Path | None = None,
    runner_dir: Path | None = None,
    uploads_dir: Path | None = None,
    log_file: Path | None = None,
    model_override: Any = None,
    repair_model_override: Any = None,
    referee_model_override: Any = None,
    max_turns_override: int | None = None,
    focus_mode: str = "auto",
    model_slot_override: str | None = None,
    repair_slot_override: str | None = None,
    referee_slot_override: str | None = None,
    fallback_slots_override: list[str] | None = None,
    attempt_prefix: str = "BSD",
    activity_filename: str = "latest_activity.json",
) -> dict[str, Any]:
    l_dir = Path(lean_dir) if lean_dir is not None else (ROOT / "proofs" / "bsd_v1_lean")
    r_dir = Path(reports_dir) if reports_dir is not None else (ROOT / "reports" / "bsd_dag")
    run_dir = Path(runner_dir) if runner_dir is not None else (ROOT / "reports" / "bsd_runner")
    r_dir.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)
    normalized_focus = str(focus_mode or "auto").strip().lower()
    is_classical_worker = normalized_focus == "classical"
    prefix_clean = re.sub(r"[^A-Za-z0-9_]", "_", str(attempt_prefix or "BSD")).strip("_") or "BSD"

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file is not None:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(str(log_file), mode="a", encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s [%(name)s]: %(message)s",
        handlers=handlers,
        force=True,
    )

    pid_path = run_dir / "runner.pid"
    heartbeat_path = run_dir / "heartbeat.txt"
    state_path = run_dir / "runner_state.json"
    dag_path = r_dir / "goal_dag.json"
    live_md_path = r_dir / ("live_summary_classical.md" if is_classical_worker else "live_summary.md")

    # Singleton guard: prevent two concurrent runners from colliding on BSD/Candidates & goal_dag.json
    # Note: allow parent trampoline PID (os.getppid()) when launched via uv venv shim / dashboard.
    if pid_path.exists():
        try:
            existing_pid = int(pid_path.read_text(encoding="utf-8").strip())
            if existing_pid not in (os.getpid(), os.getppid()) and _pid_is_alive(existing_pid):
                logger.warning(
                    "Baska bir BSD kosucusu zaten aktif (PID=%d); cift calismayi onlemek icin cikiliyor.",
                    existing_pid,
                )
                return {
                    "run_id": "ALREADY_RUNNING",
                    "waves_completed": 0,
                    "existing_pid": existing_pid,
                    "exit_code": 0,
                }
        except Exception:
            pass

    atomic_write_text_safe(pid_path, str(os.getpid()))
    hb_lock = threading.Lock()

    def _touch_hb(msg: str) -> None:
        with hb_lock:
            atomic_write_text_safe(
                heartbeat_path,
                f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {msg}\n",
            )

    run_id = f"{prefix_clean}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    logger.info("=" * 72)
    logger.info("REINMANN BSD ZERO-ESCAPE OTONOM ARASTIRMA MOTORU [%s] (Focus=%s)", run_id, normalized_focus.upper())
    logger.info("Lean=%s | DAG=%s | MaxWaves=%s", l_dir, dag_path, max_waves or "7/24 sinirsiz")
    logger.info("=" * 72)

    wall = BSDKernelSubmissionWall(lean_dir=l_dir, reports_dir=r_dir / "kernel")
    purged = wall.purge_sanity_test_artifacts()
    if purged:
        logger.info("Eski sanity test kalintilari temizlendi: %s", purged)
    _touch_hb("Initializing Lean 4.33.1 BSD wall...")
    wall.ensure_initialized()

    dag = BSDProofDAG(dag_path)
    journal = BSDResearchJournal(r_dir, latest_filename=activity_filename)
    knowledge = BSDKnowledgeStore(uploads_dir=uploads_dir)
    idea_lab = BSDIdeaLab(r_dir / "idea_lab.json")
    blueprint = BSDBlueprint(r_dir / "blueprint.json")
    if not is_classical_worker:
        try:
            seeded = idea_lab.seed_architectural_matrix(run_python=True)
            if seeded:
                logger.info("Mimari çok-alanlı tohum fikirler eklendi: +%s yeni fikir", len(seeded))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Mimari fikir tohumlama atlandi: %s", exc)
        try:
            blueprint.sync(idea_lab, dag)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Blueprint baslangic senkronu atlandi: %s", exc)
    mathlib_search = BSDMathlibSearch(l_dir, r_dir / "mathlib_index.sqlite")
    _touch_hb("Indexing local Mathlib 4.33.1 + FormalConjectures + RH/GRH corpus...")
    try:
        idx_stats = mathlib_search.ensure_index()
        logger.info(
            "Yerel arama indeksi hazir (v%s): %s bildirim [mathlib=%s, fc=%s, fc_mathlib=%s, rh_grh_lean=%s, rh_grh_notes=%s, cached=%s, %.2fs]",
            idx_stats.get("schema_version", "2"),
            idx_stats.get("indexed_count", 0),
            idx_stats.get("mathlib_count", "-"),
            idx_stats.get("fc_count", "-"),
            idx_stats.get("fc_mathlib_count", "-"),
            idx_stats.get("rh_grh_lean_count", "-"),
            idx_stats.get("rh_grh_notes_count", "-"),
            idx_stats.get("cached", False),
            idx_stats.get("elapsed_s", 0.0),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Mathlib indeksi olusturulamadi: %s", exc)
    literature_scout = BSDLiteratureScout(r_dir / "literature_cache.json")
    explorer = BSDZeroEscapeExplorer(
        wall,
        dag,
        journal,
        knowledge,
        idea_lab=idea_lab,
        mathlib_search=mathlib_search,
        literature_scout=literature_scout,
        enable_idea_synthesis=(not is_classical_worker),
    )

    prev_state: dict[str, Any] = {}
    if state_path.exists():
        try:
            raw_prev = json.loads(state_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw_prev, dict):
                prev_state = raw_prev
        except Exception:
            pass

    wave_idx, attempt_idx = _recover_wave_attempt_counters(
        state_path,
        r_dir,
        l_dir,
        attempt_prefix=prefix_clean,
    )

    def _persist_state(
        *,
        status: str,
        last_node: str,
        last_served_model: str | None,
        current_attempt_id: str = "",
        breakthrough: bool = False,
    ) -> tuple[dict[str, int], int]:
        dag_cnt_now = dag.counts()
        ver_cnt_now = len(wall.verified_modules())
        payload: dict[str, Any] = {
            "run_id": run_id,
            "status": status,
            "wave_idx": wave_idx,
            "attempt_idx": attempt_idx,
            "dag_counts": dag_cnt_now,
            "verified_modules": ver_cnt_now,
            "last_node": last_node,
            "last_served_model": last_served_model,
            "breakthrough_halt": breakthrough,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        if current_attempt_id:
            payload["current_attempt_id"] = current_attempt_id
        atomic_write_text_safe(state_path, json.dumps(payload, ensure_ascii=False, indent=2))
        return dag_cnt_now, ver_cnt_now

    init_dag_cnt, init_ver_cnt = _persist_state(
        status="READY",
        last_node=str(prev_state.get("last_node") or ""),
        last_served_model=prev_state.get("last_served_model"),
        breakthrough=bool(prev_state.get("breakthrough_halt", False)),
    )

    waves_this_run = 0
    consecutive_errors = 0
    last_node_seen = str(prev_state.get("last_node") or "")
    last_model_seen = prev_state.get("last_served_model")
    breakthrough_info: dict[str, Any] | None = None
    no_eligible_target = False
    _touch_hb(f"Ready | wave={wave_idx} | attempt={attempt_idx} | dag={init_dag_cnt} | verified={init_ver_cnt}")

    try:
        while not _STOP_REQUESTED:
            try:
                # Propagate any satisfied reductions first
                for prop in dag.propagate(wall):
                    if prop.breakthrough_halt:
                        breakthrough_info = {
                            "claimed_target": prop.claimed_target,
                            "breakthrough_dir": prop.breakthrough_dir,
                        }
                        break
                if breakthrough_info is not None:
                    logger.info("BREAKTHROUGH! %s -> %s", breakthrough_info["claimed_target"], breakthrough_info["breakthrough_dir"])
                    break
                if max_waves > 0 and waves_this_run >= max_waves:
                    break

                cfg = _load_runtime_config(r_dir)
                max_turns = max_turns_override if max_turns_override is not None else int(cfg.get("max_turns", 5))
                wave_pause_s = int(cfg.get("wave_pause_s", 20))
                thinking_mode = str(cfg.get("thinking_mode", "auto"))
                if normalized_focus == "higher_rank":
                    higher_rank_focus = True
                elif normalized_focus == "all":
                    higher_rank_focus = False
                elif is_classical_worker:
                    higher_rank_focus = False
                else:
                    higher_rank_focus = bool(cfg.get("higher_rank_focus", True))

                effective_cfg = dict(cfg)
                if model_slot_override:
                    effective_cfg["model_slot"] = model_slot_override
                if repair_slot_override:
                    effective_cfg["repair_slot"] = repair_slot_override

                if model_override is not None:
                    primary_model, repair_model, referee_model = (
                        model_override,
                        repair_model_override,
                        referee_model_override,
                    )
                else:
                    primary_model, repair_model, referee_model = _resolve_models(
                        effective_cfg,
                        strict_fallbacks=fallback_slots_override,
                        referee_slot_override=referee_slot_override,
                    )

                focus_label = "CLASSICAL" if is_classical_worker else ("RANK>=2" if higher_rank_focus else "ALL_WEAK")
                worker_focus = "classical" if is_classical_worker else ("higher_rank" if higher_rank_focus else "all")
                try:
                    verified_modules_now = sorted(str(m) for m in (wall.verified_modules() or []))
                except Exception:
                    verified_modules_now = None
                selection = dag.select_targets(
                    count=1,
                    weak_bsd_only=True,
                    higher_rank_focus=higher_rank_focus,
                    classical_only=is_classical_worker,
                    attempt_history=journal.load_attempts(limit=0),
                    worker_focus=worker_focus,
                    verified_modules=verified_modules_now,
                )
                chosen = selection["nodes"]
                sel_report = selection["report"]
                if not chosen:
                    if sel_report.get("status") == "NO_ELIGIBLE_TARGET":
                        no_eligible_target = True
                        logger.warning(
                            "NO_ELIGIBLE_TARGET (%s): acik dugum var ama bu isci icin uygun Weak hedefi yok — "
                            "bu bir basari veya kok kapanisi DEGILDIR.",
                            focus_label,
                        )
                        for nid, why in (sel_report.get("excluded") or {}).items():
                            logger.warning("   dislanan %s: %s — %s", nid, why.get("reason"), why.get("detail"))
                        dag.journal(
                            f"NO_ELIGIBLE_TARGET ({focus_label}): uygun Weak hedefi yok; dislananlar="
                            f"{sorted((sel_report.get('excluded') or {}).keys())}"
                        )
                        _persist_state(
                            status="NO_ELIGIBLE_TARGET",
                            last_node=last_node_seen,
                            last_served_model=last_model_seen,
                            breakthrough=False,
                        )
                    else:
                        logger.info("Acik DAG dugumu kalmadi (%s) — temiz cikis.", normalized_focus.upper())
                    break

                wave_idx += 1
                waves_this_run += 1
                node = chosen[0]
                attempt_idx += 1
                aid = f"{prefix_clean}_W{wave_idx:04d}_A{attempt_idx:05d}"
                last_node_seen = node.node_id

                # Persist wave/attempt counters IMMEDIATELY at wave start so a mid-wave crash never reuses IDs
                _persist_state(
                    status="RUNNING",
                    last_node=node.node_id,
                    last_served_model=str(getattr(primary_model, "model_id", "") or last_model_seen or ""),
                    current_attempt_id=aid,
                    breakthrough=False,
                )
                _touch_hb(f"Wave {wave_idx} Start | {aid} -> {node.node_id}")
                rationale = str((sel_report.get("rationale") or {}).get(node.node_id) or "")
                deferred_repeat = sel_report.get("deferred_repeat") or []
                logger.info(
                    "SECIM | %s | hedef=%s | gerekce=%s",
                    focus_label,
                    node.node_id,
                    rationale,
                )
                if deferred_repeat:
                    logger.info(
                        "   ertelenen tekrar: %s",
                        [str(d.get("node_id")) for d in deferred_repeat],
                    )
                dag.journal(
                    f"SECIM {aid} ({focus_label}): {node.node_id} | {rationale}"
                    + (
                        f" | ertelenen tekrar: {[str(d.get('node_id')) for d in deferred_repeat]}"
                        if deferred_repeat
                        else ""
                    )
                )
                logger.info(
                    "Dalga %d Basliyor | %s | Hedef=%s (depth=%d, attempts=%d) | Focus=%s | ModelSlot=%s | MaxTurns=%d",
                    wave_idx,
                    aid,
                    node.node_id,
                    node.depth,
                    node.attempts,
                    focus_label,
                    effective_cfg.get("model_slot", "auto"),
                    max_turns,
                )

                res = explorer.run_node_attempt(
                    primary_model,
                    attempt_id=aid,
                    node_id=node.node_id,
                    max_turns=max_turns,
                    thinking_mode=thinking_mode,
                    repair_model=repair_model,
                    referee_model=referee_model,
                    on_progress=_touch_hb,
                    worker_focus=worker_focus,
                )
                consecutive_errors = 0
                last_model_seen = res.get("served_model") or last_model_seen
                logger.info(
                    "  [%s] %s | accepted=%s | stage=%s | code=%s | model=%s | %.1fs | tok=%d",
                    aid,
                    node.node_id,
                    res["accepted"],
                    res["stage_reached"],
                    res["rejection_code"] or "OK",
                    res["served_model"],
                    res["duration_s"],
                    res["total_tokens"],
                )
                if res.get("breakthrough_halt"):
                    breakthrough_info = {
                        "attempt_id": aid,
                        "claimed_target": res.get("claimed_target"),
                        "breakthrough_dir": res.get("breakthrough_dir"),
                    }

                dag_cnt, ver_cnt = _persist_state(
                    status="BREAKTHROUGH" if breakthrough_info else "IDLE",
                    last_node=node.node_id,
                    last_served_model=res.get("served_model"),
                    current_attempt_id=aid,
                    breakthrough=bool(breakthrough_info),
                )
                _touch_hb(f"Wave {wave_idx} Done | dag={dag_cnt} | verified={ver_cnt}")

                summary_md = (
                    f"# REINMANN BSD Otonom Araştırma Özeti (`{run_id}`)\n\n"
                    f"- **Durum:** `{'BREAKTHROUGH' if breakthrough_info else 'RUNNING'}`\n"
                    f"- **Dalga:** `{wave_idx}` | **Deneme:** `{attempt_idx}`\n"
                    f"- **DAG:** `open={dag_cnt['open']} | reduced={dag_cnt['reduced']} | closed={dag_cnt['closed']} | total={dag_cnt['total']}`\n"
                    f"- **Doğrulanmış Modül:** `{ver_cnt}`\n"
                    f"- **Son Model:** `{res.get('served_model')}`\n\n"
                    f"## Proof DAG\n{dag.build_dag_status_summary()}\n"
                )
                atomic_write_text_safe(live_md_path, summary_md)
                try:
                    blueprint.sync(idea_lab, dag)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Blueprint dalga senkronu atlandi: %s", exc)

                if breakthrough_info is not None:
                    break
                if max_waves > 0 and waves_this_run >= max_waves:
                    break

                # Short interruptible pause between waves
                for _ in range(max(1, wave_pause_s)):
                    if _STOP_REQUESTED:
                        break
                    time.sleep(1.0)
            except StatementTamperError:
                logger.critical("GATE 1 IMMUTABILITY VIOLATION — fail-closed halt!")
                raise
            except Exception as exc:  # noqa: BLE001
                consecutive_errors += 1
                backoff_s = min(120, 15 * consecutive_errors) if max_waves == 0 else 1
                logger.exception("Dalga sirasinda beklenmeyen hata (#%d): %s — %ds sonra devam edilecek.", consecutive_errors, exc, backoff_s)
                _persist_state(
                    status="RECOVERING",
                    last_node=last_node_seen,
                    last_served_model=last_model_seen,
                    breakthrough=False,
                )
                _touch_hb(f"Recovering from error #{consecutive_errors}: {type(exc).__name__}: {str(exc)[:120]}")
                if max_waves > 0 and waves_this_run >= max_waves:
                    break
                for _ in range(backoff_s):
                    if _STOP_REQUESTED:
                        break
                    time.sleep(1.0)
    finally:
        if _STOP_REQUESTED and breakthrough_info is None:
            try:
                _persist_state(
                    status="STOPPED",
                    last_node=last_node_seen,
                    last_served_model=last_model_seen,
                    breakthrough=False,
                )
            except Exception:
                pass
        if pid_path.exists():
            try:
                if pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    pid_path.unlink()
            except OSError:
                pass

    exit_code = BREAKTHROUGH_EXIT_CODE if breakthrough_info is not None else 0
    return {
        "run_id": run_id,
        "waves_completed": waves_this_run,
        "dag_counts": dag.counts(),
        "verified_modules": len(wall.verified_modules()),
        "breakthrough": breakthrough_info,
        "no_eligible_target": no_eligible_target,
        "exit_code": exit_code,
    }


def main(argv: list[str] | None = None) -> int:
    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    parser = argparse.ArgumentParser(description="REINMANN BSD 7/24 Zero-Escape Otonom Arastirma Kosucusu")
    parser.add_argument("--waves", type=int, default=0, help="0 = 7/24 sinirsiz, N > 0 = N dalga calistir")
    parser.add_argument("--max-turns", type=int, default=None, help="deneme basina maksimum Lean geri-bildirim turu")
    parser.add_argument("--reports-dir", default=None, help="BSD DAG/journal klasoru")
    parser.add_argument("--runner-dir", default=None, help="heartbeat/log/pid klasoru")
    parser.add_argument("--log-file", default=None, help="opsiyonel append modunda log dosyasi yolu")
    parser.add_argument("--focus", default="auto", choices=["auto", "higher_rank", "classical", "all"], help="DAG dugum odak modu")
    parser.add_argument("--model-slot", default=None, help="birincil model slot zorlamasi")
    parser.add_argument("--repair-slot", default=None, help="Lean onarim model slot zorlamasi")
    parser.add_argument("--referee-slot", default=None, help="Skeptic hakem model slot zorlamasi")
    parser.add_argument("--fallback-slots", nargs="*", default=None, help="yalnizca bu yedek slot listesini kullan")
    parser.add_argument("--attempt-prefix", default="BSD", help="deneme kimligi oneki (orn. BSD veya BSD_CLS)")
    parser.add_argument("--activity-file", default="latest_activity.json", help="canli aktivite JSON dosya adi")
    args = parser.parse_args(argv)

    out = run_bsd_research_loop(
        max_waves=args.waves,
        reports_dir=Path(args.reports_dir) if args.reports_dir else None,
        runner_dir=Path(args.runner_dir) if args.runner_dir else None,
        log_file=Path(args.log_file) if args.log_file else None,
        max_turns_override=args.max_turns,
        focus_mode=args.focus,
        model_slot_override=args.model_slot,
        repair_slot_override=args.repair_slot,
        referee_slot_override=args.referee_slot,
        fallback_slots_override=list(args.fallback_slots) if args.fallback_slots is not None else None,
        attempt_prefix=args.attempt_prefix,
        activity_filename=args.activity_file,
    )
    return int(out.get("exit_code", 0))


if __name__ == "__main__":
    raise SystemExit(main())
