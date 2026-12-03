"""
src/reinmann/web/bsd_dashboard.py — BSD Otonom Araştırma Motoru Web Arayüzü & API (FastAPI).

Özellikler:
  - Canlı "En Son Ajan Ne Dedi?" akışı (mat. fikir, RH/GRH köprüsü, kullanılan belgeler,
    Lean 4 kodu, derleyici teşhisi, aktif model, tur geçmişi).
  - Canlı dosya yükleme (.md, .txt, .tex, .lean, .json, .py, .pdf) ve hızlı matematik notu ekleme;
    yüklenen dosyalar 7/24 çalışan ajan tarafından bir sonraki turda otomatik okunur.
  - Yerleşik Alpöge–Claude RH/GRH kanıt notları ve `lean-grh` ifadeleri önizlemesi.
  - Proof DAG görüntüleyici + düğüm önceliklendirme (pin) + insan ipucu ekleme.
  - 7/24 koşucu Başlat / Durdur / 1 Dalga Çalıştır + canlı model seçimi + model sağlık kontrolü.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from reinmann.experiments.bsd_blueprint import BSDBlueprint
from reinmann.experiments.bsd_explorer import BSDResearchJournal
from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
from reinmann.experiments.bsd_kernel_engine import BSDKernelSubmissionWall
from reinmann.experiments.bsd_literature_scout import BSDLiteratureScout
from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch
from reinmann.experiments.bsd_proof_dag import BSDProofDAG
from reinmann.experiments.bsd_supervisor import SupervisorManager
from reinmann.knowledge.bsd_knowledge import (
    ALLOWED_UPLOAD_EXTENSIONS,
    BSDKnowledgeStore,
)
from reinmann.verify.process_guard import atomic_write_text_safe

AMS_ROOT = Path(__file__).resolve().parents[3]
try:
    from dotenv import load_dotenv
    load_dotenv(AMS_ROOT / ".env")
except ImportError:
    pass

DEFAULT_LEAN_DIR = AMS_ROOT / "proofs" / "bsd_v1_lean"
DEFAULT_REPORTS_DIR = AMS_ROOT / "reports" / "bsd_dag"
DEFAULT_RUNNER_DIR = AMS_ROOT / "reports" / "bsd_runner"

MODEL_PROFILE_OPTIONS: list[dict[str, str]] = [
    {"id": "auto", "label": "Otomatik (GPT-6 Luna Free → Ergo 1.0 Free → DeepSeek V4.1 Flash → Mistral 1T → Step-5 → Nemotron 550B → Kimi K3.1)"},
    {"id": "explabs-gpt-6-luna-free", "label": "Experiential Ücretsiz — GPT-6 Luna (1M/1M günlük, 1.05M ctx)"},
    {"id": "explabs-deepseek-v4.1-flash-free", "label": "Experiential Ücretsiz — DeepSeek V4.1 Flash (1M ctx, hızlı muhakeme)"},
    {"id": "explabs-ergo-1.0-free", "label": "Experiential Ücretsiz — Amazon Ergo 1.0 (1M ctx, 3629 tok/s)"},
    {"id": "mistral-large-4-1t-a52b", "label": "NVIDIA NIM — Mistral Large 4 1T (Le Chat 1T)"},
    {"id": "step-5-preview", "label": "NVIDIA NIM — Step-5 Preview (Hızlı)"},
    {"id": "nemotron-550b", "label": "NVIDIA NIM — Nemotron-3 Ultra 550B"},
    {"id": "kimi-k3.1-pro", "label": "NVIDIA NIM — Kimi K3.1 Pro (Derin Muhakeme)"},
    {"id": "nemotron-3.5-super-vl", "label": "NVIDIA NIM — Nemotron 3.5 Super 120B"},
    {"id": "or-ernie-5.5-flash-free", "label": "OpenRouter Ücretsiz — Baidu ERNIE 5.5 Flash"},
    {"id": "or-nemotron-120b-free", "label": "OpenRouter Ücretsiz — Nemotron 3.5 Super 120B"},
    {"id": "or-flint-v1-free", "label": "OpenRouter Ücretsiz — Recursive Flint v1.0"},
]


class UploadFileRequest(BaseModel):
    filename: str
    content_base64: str
    title: str = ""
    tags: list[str] = []
    priority: str = "high"


class AddNoteRequest(BaseModel):
    title: str
    content: str
    tags: list[str] = []
    priority: str = "high"


class ToggleDocRequest(BaseModel):
    enabled: bool


class PinNodeRequest(BaseModel):
    pinned: bool


class HintNodeRequest(BaseModel):
    hint: str


class AddIdeaRequest(BaseModel):
    node_id: str = "GLOBAL"
    title: str
    source_a: str
    source_b: str
    bridge_mechanism: str
    proposed_lemma_sketch: str = ""
    python_code: str = ""
    pinned: bool = True


class PinIdeaRequest(BaseModel):
    pinned: bool


class RefuteIdeaRequest(BaseModel):
    reason: str = ""


class SynthesizeIdeaRequest(BaseModel):
    node_id: str = ""


class SupervisorRunRequest(BaseModel):
    dry_run: bool = False
    sync: bool = False


class RunnerConfigRequest(BaseModel):
    model_slot: str = "auto"
    repair_slot: str = "explabs-deepseek-v4.1-flash-free"
    max_turns: int = 5
    wave_pause_s: int = 20
    thinking_mode: str = "auto"
    higher_rank_focus: bool = True


def _default_config() -> dict[str, Any]:
    return {
        "model_slot": "auto",
        "repair_slot": "explabs-deepseek-v4.1-flash-free",
        "max_turns": 5,
        "wave_pause_s": 20,
        "thinking_mode": "auto",
        "higher_rank_focus": True,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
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


def _kill_pid_tree(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class RunnerManager:
    """Manages the 24/7 BSD research runner subprocess and live runtime config."""

    def __init__(
        self,
        ams_root: Path,
        reports_dir: Path,
        runner_dir: Path,
        *,
        stale_timeout_s: int = 1800,
        watchdog_interval_s: float = 60.0,
        enable_watchdog: bool = True,
        extra_args: list[str] | None = None,
        label: str = "Kosucu",
    ) -> None:
        self.ams_root = Path(ams_root)
        self.reports_dir = Path(reports_dir)
        self.runner_dir = Path(runner_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.runner_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.reports_dir / "runner_config.json"
        self.pid_path = self.runner_dir / "runner.pid"
        self.heartbeat_path = self.runner_dir / "heartbeat.txt"
        self.state_path = self.runner_dir / "runner_state.json"
        self.log_path = self.runner_dir / "runner.log"
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[Any] | None = None
        self.stale_timeout_s = max(5, int(stale_timeout_s))
        self.watchdog_interval_s = max(0.5, float(watchdog_interval_s))
        self.enable_watchdog = bool(enable_watchdog)
        self.extra_args = list(extra_args) if extra_args else []
        self.label = str(label or "Kosucu")
        self._desired_24x7 = False
        self._started_at = 0.0
        self._stale_restarts = 0
        self._watchdog_thread: threading.Thread | None = None

    def load_config(self) -> dict[str, Any]:
        cfg = _default_config()
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    cfg.update(raw)
            except Exception:
                pass
        return cfg

    def save_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = self.load_config()
            cfg.update(updates)
            cfg["max_turns"] = max(1, min(10, int(cfg.get("max_turns", 5))))
            cfg["wave_pause_s"] = max(5, min(600, int(cfg.get("wave_pause_s", 20))))
            cfg["higher_rank_focus"] = bool(cfg.get("higher_rank_focus", True))
            cfg["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            atomic_write_text_safe(self.config_path, json.dumps(cfg, ensure_ascii=False, indent=2))
            return cfg

    def current_pid(self) -> int:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return int(self._proc.pid)
            if self.pid_path.exists():
                try:
                    pid = int(self.pid_path.read_text(encoding="utf-8").strip())
                    if _pid_alive(pid):
                        return pid
                except Exception:
                    pass
            return 0

    def status(self) -> dict[str, Any]:
        pid = self.current_pid()
        running = pid > 0
        hb_text = ""
        hb_age_s: float | None = None
        if self.heartbeat_path.exists():
            try:
                hb_text = self.heartbeat_path.read_text(encoding="utf-8", errors="replace").strip()
                hb_age_s = round(max(0.0, time.time() - self.heartbeat_path.stat().st_mtime), 1)
            except OSError:
                pass
        state_obj: dict[str, Any] = {}
        if self.state_path.exists():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    state_obj = raw
            except Exception:
                pass
        return {
            "running": running,
            "pid": pid,
            "heartbeat": hb_text,
            "heartbeat_age_s": hb_age_s,
            "runner_state": state_obj,
            "config": self.load_config(),
            "watchdog_enabled": self.enable_watchdog,
            "watchdog_active": self._desired_24x7,
            "stale_restarts": self._stale_restarts,
        }

    def _append_runner_log(self, line: str) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {line}\n")
        except OSError:
            pass

    def _ensure_watchdog_thread(self) -> None:
        if not self.enable_watchdog:
            return
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            return
        t = threading.Thread(target=self._watchdog_loop, name="bsd-runner-watchdog", daemon=True)
        self._watchdog_thread = t
        t.start()

    def _watchdog_loop(self) -> None:
        while self.enable_watchdog:
            time.sleep(self.watchdog_interval_s)
            try:
                self.check_watchdog_once()
            except Exception:  # noqa: BLE001
                pass

    def check_watchdog_once(self, now: float | None = None) -> dict[str, Any]:
        """Checks 24/7 runner liveness and auto-restarts on unexpected exit or stale heartbeat."""
        with self._lock:
            if not self._desired_24x7:
                return {"action": "idle"}

            if self.state_path.exists():
                try:
                    st = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
                    if isinstance(st, dict) and st.get("status") == "BREAKTHROUGH":
                        self._desired_24x7 = False
                        return {"action": "breakthrough_halt"}
                except Exception:
                    pass

            cur_now = float(now) if now is not None else time.time()
            pid = self.current_pid()
            if pid <= 0:
                self._append_runner_log("[WATCHDOG] 24/7 runner exited unexpectedly; restarting.")
                self._stale_restarts += 1
                self.start(max_waves=0)
                return {"action": "restarted_exited", "stale_restarts": self._stale_restarts}

            if self._started_at > 0 and (cur_now - self._started_at) > self.stale_timeout_s:
                if self.heartbeat_path.exists():
                    try:
                        age = max(0.0, cur_now - self.heartbeat_path.stat().st_mtime)
                    except OSError:
                        age = 0.0
                    if age > self.stale_timeout_s:
                        self._append_runner_log(
                            f"[WATCHDOG] Stale heartbeat ({age:.0f}s > {self.stale_timeout_s}s) on PID={pid}; "
                            "killing and restarting 24/7 runner."
                        )
                        pids_to_kill: list[int] = [pid]
                        if self._proc is not None and self._proc.poll() is None:
                            ppid = int(self._proc.pid)
                            if ppid not in pids_to_kill:
                                pids_to_kill.append(ppid)
                        if self.pid_path.exists():
                            try:
                                fpid = int(self.pid_path.read_text(encoding="utf-8").strip())
                                if fpid > 0 and fpid not in pids_to_kill:
                                    pids_to_kill.append(fpid)
                            except Exception:
                                pass
                        for kp in pids_to_kill:
                            _kill_pid_tree(kp)
                        self._proc = None
                        if self.pid_path.exists():
                            try:
                                self.pid_path.unlink()
                            except OSError:
                                pass
                        self._stale_restarts += 1
                        self.start(max_waves=0)
                        return {"action": "restarted_stale", "killed_pids": pids_to_kill, "stale_restarts": self._stale_restarts}

            return {"action": "healthy", "pid": pid}

    def start(self, max_waves: int = 0) -> dict[str, Any]:
        with self._lock:
            self._desired_24x7 = int(max_waves) == 0
            if self.current_pid() > 0:
                if self._started_at <= 0:
                    self._started_at = time.time()
                if self._desired_24x7:
                    self._ensure_watchdog_thread()
                return {"started": False, "message": "Kosucu zaten calisiyor.", **self.status()}
            script = self.ams_root / "scripts" / "run_bsd_research.py"
            if not script.exists():
                raise RuntimeError(f"Runner script bulunamadi: {script}")
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            src_dir = str(self.ams_root / "src")
            env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            elan_bin = str((Path.home() / ".elan" / "bin").resolve())
            if elan_bin.lower() not in env.get("PATH", "").lower():
                env["PATH"] = elan_bin + os.pathsep + env.get("PATH", "")

            cmd = [
                sys.executable,
                str(script),
                "--waves", str(int(max_waves)),
                "--reports-dir", str(self.reports_dir),
                "--runner-dir", str(self.runner_dir),
                *self.extra_args,
            ]
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = self.log_path.open("a", encoding="utf-8")
            creationflags = 0
            if os.name == "nt":
                creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.ams_root),
                    env=env,
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    creationflags=creationflags,
                )
            finally:
                try:
                    log_fh.close()
                except OSError:
                    pass
            atomic_write_text_safe(self.pid_path, str(self._proc.pid))
            self._started_at = time.time()
            if self._desired_24x7:
                self._ensure_watchdog_thread()
            return {"started": True, "message": f"{self.label} baslatildi (PID={self._proc.pid}).", **self.status()}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._desired_24x7 = False
            pids_to_kill: list[int] = []
            if self._proc is not None and self._proc.poll() is None:
                pids_to_kill.append(int(self._proc.pid))
            if self.pid_path.exists():
                try:
                    file_pid = int(self.pid_path.read_text(encoding="utf-8").strip())
                    if file_pid > 0 and file_pid not in pids_to_kill and _pid_alive(file_pid):
                        pids_to_kill.append(file_pid)
                except Exception:
                    pass
            if not pids_to_kill:
                self._proc = None
                return {"stopped": False, "message": "Calisan kosucu yok.", **self.status()}
            for p in pids_to_kill:
                _kill_pid_tree(p)
            self._proc = None
            if self.pid_path.exists():
                try:
                    self.pid_path.unlink()
                except OSError:
                    pass
            if self.state_path.exists():
                try:
                    st = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
                    if isinstance(st, dict) and st.get("status") != "BREAKTHROUGH":
                        st["status"] = "STOPPED"
                        st["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        atomic_write_text_safe(self.state_path, json.dumps(st, ensure_ascii=False, indent=2))
                except Exception:
                    pass
            return {"stopped": True, "message": f"Kosucu durduruldu (PID={','.join(map(str, pids_to_kill))}).", **self.status()}


def create_bsd_dashboard_app(
    *,
    lean_dir: Path | None = None,
    reports_dir: Path | None = None,
    runner_dir: Path | None = None,
    uploads_dir: Path | None = None,
) -> FastAPI:
    l_dir = Path(lean_dir) if lean_dir is not None else DEFAULT_LEAN_DIR
    r_dir = Path(reports_dir) if reports_dir is not None else DEFAULT_REPORTS_DIR
    run_dir = Path(runner_dir) if runner_dir is not None else DEFAULT_RUNNER_DIR

    dag_path = r_dir / "goal_dag.json"
    journal = BSDResearchJournal(r_dir)
    classical_journal = BSDResearchJournal(r_dir, latest_filename="latest_activity_classical.json")
    knowledge = BSDKnowledgeStore(uploads_dir=uploads_dir)
    idea_lab = BSDIdeaLab(r_dir / "idea_lab.json")
    runner_mgr = RunnerManager(AMS_ROOT, r_dir, run_dir)
    classical_runner_dir = run_dir.parent / "bsd_runner_classical"
    classical_runner_mgr = RunnerManager(
        AMS_ROOT,
        r_dir,
        classical_runner_dir,
        extra_args=[
            "--focus", "classical",
            "--model-slot", "zai-glm-4.7-flash-free",
            "--repair-slot", "zai-glm-4.7-flash-free",
            "--referee-slot", "zai-glm-4.7-flash-free",
            "--fallback-slots", "zai-glm-4.5-flash-free",
            "--attempt-prefix", "BSD_CLS",
            "--activity-file", "latest_activity_classical.json",
        ],
        label="Klasik Kosucu (Z.ai)",
    )
    wall = BSDKernelSubmissionWall(lean_dir=l_dir, reports_dir=r_dir / "kernel")
    supervisor_mgr = SupervisorManager(
        dag_path,
        journal,
        r_dir,
        wall=wall,
        is_active_fn=lambda: bool(runner_mgr.current_pid() > 0 or classical_runner_mgr.current_pid() > 0),
        interval_s=2700.0,
        enable_scheduler=True,
    )
    synth_lock = threading.Lock()
    synth_active_nodes: set[str] = set()

    def _resolve_synthesis_models() -> tuple[Any, Any]:
        from reinmann.llm.providers.fallback import FallbackModel
        from reinmann.llm.registry import Registry

        reg = Registry()
        cfg = runner_mgr.load_config()
        slot = str(cfg.get("model_slot") or "auto").strip()
        rep_slot = str(cfg.get("repair_slot") or "explabs-deepseek-v4.1-flash-free").strip()

        def _chain(primary_slot: str, defaults: list[str]) -> Any:
            order: list[str] = []
            for s in [primary_slot, *defaults]:
                if s and s != "auto" and s not in order:
                    order.append(s)
            chain: Any = None
            for s in reversed(order):
                m = reg._create_from_slot(s)
                if m is None:
                    continue
                if chain is None:
                    chain = m
                else:
                    chain = FallbackModel(m, chain, s, getattr(chain, "model_id", "fallback"))
            return chain

        primary = reg.model("R:MATHEMATICIAN") if (not slot or slot == "auto") else _chain(
            slot, ["kimi-k3.1-pro", "mistral-large-4-1t-a52b", "explabs-gpt-6-luna-free", "step-5-preview", "explabs-deepseek-v4.1-flash-free"]
        )
        referee = reg.model("R:SKEPTIC") or _chain(
            "step-5-preview", ["mistral-large-4-1t-a52b", "nemotron-550b", rep_slot]
        )
        return primary, referee

    app = FastAPI(title="İDRAK / REINMANN — BSD Otonom Araştırma Konsolu", version="2.0")

    def _get_dag() -> BSDProofDAG:
        return BSDProofDAG(dag_path)

    blueprint = BSDBlueprint(r_dir / "blueprint.json")

    @app.get("/api/blueprint")
    def api_blueprint() -> dict[str, Any]:
        return blueprint.sync(idea_lab, _get_dag())

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        return HTMLResponse(_DASHBOARD_HTML)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/state")
    def api_state() -> dict[str, Any]:
        dag = _get_dag()
        attempts = journal.load_attempts(limit=500)
        latest = journal.read_live_activity()
        last_att = attempts[-1] if attempts else None
        all_docs = knowledge.list_documents(include_builtin=True)
        builtin_docs = [d for d in all_docs if d.get("source_kind", "").startswith("BUILTIN")]
        user_docs = [d for d in all_docs if not d.get("source_kind", "").startswith("BUILTIN")]
        idea_lab.reload()
        return {
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "runner": runner_mgr.status(),
            "classical_runner": classical_runner_mgr.status(),
            "supervisor": supervisor_mgr.status(),
            "dag_counts": dag.counts(),
            "verified_count": len(wall.verified_modules()),
            "total_attempts": len(attempts),
            "accepted_attempts": sum(1 for a in attempts if a.get("accepted")),
            "user_docs_count": len(user_docs),
            "user_docs_enabled": sum(1 for d in user_docs if d.get("enabled", True)),
            "builtin_docs_count": len(builtin_docs),
            "idea_lab_counts": idea_lab.counts(),
            "latest_activity": latest,
            "latest_activity_classical": classical_journal.read_live_activity(),
            "last_attempt": last_att,
            "model_stats": journal.model_stats(attempts=attempts),
            "model_options": MODEL_PROFILE_OPTIONS,
            "allowed_extensions": list(ALLOWED_UPLOAD_EXTENSIONS),
        }

    @app.get("/api/journal")
    def api_journal(limit: int = 30) -> dict[str, Any]:
        items = journal.load_attempts(limit=max(1, min(200, limit)))
        items.reverse()
        return {"count": len(items), "attempts": items}

    @app.get("/api/attempt/{attempt_id}")
    def api_attempt(attempt_id: str) -> dict[str, Any]:
        att = journal.get_attempt(attempt_id)
        if att is None:
            raise HTTPException(status_code=404, detail="Deneme bulunamadi.")
        return att

    @app.get("/api/dag")
    def api_dag() -> dict[str, Any]:
        dag = _get_dag()
        nodes = [dag.nodes[nid].to_dict() for nid in dag.node_order if nid in dag.nodes]
        return {"counts": dag.counts(), "nodes": nodes}

    @app.post("/api/dag/{node_id}/pin")
    def api_pin_node(node_id: str, req: PinNodeRequest) -> dict[str, Any]:
        dag = _get_dag()
        updated = dag.pin_node(node_id, req.pinned)
        if updated is None:
            raise HTTPException(status_code=404, detail="Dugum bulunamadi.")
        return {"ok": True, "node": updated.to_dict()}

    @app.post("/api/dag/{node_id}/hint")
    def api_hint_node(node_id: str, req: HintNodeRequest) -> dict[str, Any]:
        dag = _get_dag()
        updated = dag.set_human_hint(node_id, req.hint)
        if updated is None:
            raise HTTPException(status_code=404, detail="Dugum bulunamadi.")
        return {"ok": True, "node": updated.to_dict()}

    @app.get("/api/verified")
    def api_verified() -> dict[str, Any]:
        mods = wall.verified_modules()
        enriched: list[dict[str, Any]] = []
        for m in reversed(mods):
            item = dict(m)
            fpath = wall.verified_dir / f"{m.get('stem', '')}.lean"
            if fpath.exists():
                try:
                    item["source"] = fpath.read_text(encoding="utf-8")[:12000]
                except OSError:
                    item["source"] = ""
            enriched.append(item)
        return {"count": len(enriched), "modules": enriched}

    @app.get("/api/knowledge")
    def api_knowledge() -> dict[str, Any]:
        docs = knowledge.list_documents(include_builtin=True)
        return {"count": len(docs), "documents": docs}

    @app.get("/api/knowledge/{doc_id}")
    def api_knowledge_detail(doc_id: str) -> dict[str, Any]:
        meta, text = knowledge.get_document(doc_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="Belge bulunamadi.")
        return {"meta": meta, "content": text[:30000], "truncated": len(text) > 30000}

    @app.post("/api/upload")
    def api_upload(req: UploadFileRequest) -> dict[str, Any]:
        try:
            raw_bytes = base64.b64decode(req.content_base64, validate=False)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"Gecersiz base64 icerik: {exc}") from exc
        try:
            doc = knowledge.upload_file(
                filename=req.filename,
                raw_bytes=raw_bytes,
                title=req.title,
                tags=req.tags,
                priority=req.priority,
            )
            _get_dag().journal(f"KULLANICI BELGESI YUKLENDI: {doc.doc_id} ({doc.filename}, {doc.char_count} karakter)")
            return {"ok": True, "document": doc.to_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/notes")
    def api_add_note(req: AddNoteRequest) -> dict[str, Any]:
        try:
            doc = knowledge.add_note(
                title=req.title,
                content=req.content,
                tags=req.tags,
                priority=req.priority,
            )
            _get_dag().journal(f"KULLANICI NOTU EKLENDI: {doc.doc_id} ({doc.title})")
            return {"ok": True, "document": doc.to_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/knowledge/{doc_id}/toggle")
    def api_toggle_doc(doc_id: str, req: ToggleDocRequest) -> dict[str, Any]:
        updated = knowledge.toggle_document(doc_id, req.enabled)
        if updated is None:
            raise HTTPException(status_code=404, detail="Kullanici belgesi bulunamadi.")
        return {"ok": True, "document": updated}

    @app.delete("/api/knowledge/{doc_id}")
    def api_delete_doc(doc_id: str) -> dict[str, Any]:
        deleted = knowledge.delete_document(doc_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Kullanici belgesi bulunamadi.")
        return {"ok": True, "deleted": doc_id}

    @app.get("/api/ideas")
    def api_ideas(node_id: str | None = None) -> dict[str, Any]:
        idea_lab.reload()
        return {
            "counts": idea_lab.counts(),
            "ideas": idea_lab.list_ideas(node_id=node_id, include_refuted=True),
        }

    @app.post("/api/ideas")
    def api_add_idea(req: AddIdeaRequest) -> dict[str, Any]:
        if not (req.title or "").strip() or not (req.bridge_mechanism or "").strip():
            raise HTTPException(status_code=400, detail="Baslik ve kopru mekanizmasi zorunludur.")
        idea = idea_lab.add_idea(
            node_id=(req.node_id or "GLOBAL").strip() or "GLOBAL",
            title=req.title,
            source_a=req.source_a or "İnsan araştırmacı fikri",
            source_b=req.source_b or (req.node_id or "BSD Hedefi"),
            bridge_mechanism=req.bridge_mechanism,
            proposed_lemma_sketch=req.proposed_lemma_sketch,
            python_code=req.python_code,
            origin="HUMAN",
            served_model="HUMAN",
            skeptic_verdict="PROMISING" if not req.python_code.strip() else "UNREVIEWED",
            pinned=req.pinned,
            run_python=True,
        )
        return {"added": True, "idea": idea.to_dict(), "counts": idea_lab.counts()}

    @app.post("/api/ideas/{idea_id}/pin")
    def api_pin_idea(idea_id: str, req: PinIdeaRequest) -> dict[str, Any]:
        updated = idea_lab.pin_idea(idea_id, req.pinned)
        if updated is None:
            raise HTTPException(status_code=404, detail="Fikir bulunamadi.")
        if req.pinned and updated.node_id not in ("", "GLOBAL"):
            dag = _get_dag()
            node = dag.get_node(updated.node_id)
            if node is not None and node.status == "OPEN":
                dag.pin_node(updated.node_id, True)
        return {"ok": True, "idea": updated.to_dict(), "counts": idea_lab.counts()}

    @app.post("/api/ideas/{idea_id}/refute")
    def api_refute_idea(idea_id: str, req: RefuteIdeaRequest) -> dict[str, Any]:
        updated = idea_lab.mark_refuted(idea_id, req.reason or "İnsan araştırmacı tarafından çürütüldü.")
        if updated is None:
            raise HTTPException(status_code=404, detail="Fikir bulunamadi.")
        return {"ok": True, "idea": updated.to_dict(), "counts": idea_lab.counts()}

    @app.delete("/api/ideas/{idea_id}")
    def api_delete_idea(idea_id: str) -> dict[str, Any]:
        deleted = idea_lab.delete_idea(idea_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Fikir bulunamadi.")
        return {"ok": True, "deleted": idea_id, "counts": idea_lab.counts()}

    mathlib_search = BSDMathlibSearch(l_dir, r_dir / "mathlib_index.sqlite")
    literature_scout = BSDLiteratureScout(r_dir / "literature_cache.json")

    @app.get("/api/ideas/log")
    def api_ideas_log() -> dict[str, Any]:
        log_file = idea_lab.path.with_name("architectural_ideas_log.md")
        if not log_file.exists():
            idea_lab.export_markdown_log(log_file)
        text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
        return {"path": str(log_file), "markdown": text}

    @app.post("/api/ideas/synthesize")
    def api_synthesize_ideas(req: SynthesizeIdeaRequest) -> dict[str, Any]:
        dag = _get_dag()
        target_id = (req.node_id or "").strip()
        if target_id:
            node = dag.get_node(target_id)
            if node is None:
                raise HTTPException(status_code=404, detail=f"DAG dugumu bulunamadi: {target_id}")
        else:
            opens = dag.acquire_open_nodes(count=1)
            if not opens:
                raise HTTPException(status_code=400, detail="Sentez icin acik DAG dugumu yok.")
            node = opens[0]
            target_id = node.node_id

        with synth_lock:
            if target_id in synth_active_nodes:
                return {"started": False, "already_running": True, "node_id": target_id}
            synth_active_nodes.add(target_id)

        def _bg() -> None:
            try:
                primary, repair = _resolve_synthesis_models()
                if primary is None:
                    return
                k_ctx = knowledge.build_agent_prompt_context(node_title=node.title, node_lean_type=node.lean_type)
                v_sum = wall.build_context_summary()
                d_sum = dag.build_dag_status_summary()
                try:
                    literature_scout.scout_for_node(node.node_id, node.title, node.lean_type, max_papers=6)
                    lit_ctx = literature_scout.build_prompt_context(node.node_id, node.title, node.lean_type, limit=5)
                except Exception:
                    lit_ctx = ""
                try:
                    rh_hits = mathlib_search.lookup_rh_grh_for_node(node.lean_type, node.title, limit=5)
                    rh_ctx = mathlib_search.format_search_results(rh_hits, heading="RH/GRH CORPUS MATCHES")
                except Exception:
                    rh_ctx = ""
                created = idea_lab.run_synthesis_session(
                    model=primary,
                    skeptic_model=repair,
                    node=node,
                    knowledge_ctx=k_ctx,
                    rh_corpus_ctx=rh_ctx,
                    literature_ctx=lit_ctx,
                    verified_summary=v_sum,
                    dag_summary=d_sum,
                )
                if created:
                    dag.journal(
                        f"WEB_UI_SENTEZ {node.node_id}: +{len(created)} kopru hipotezi "
                        f"({sum(1 for i in created if i.skeptic_verdict == 'PROMISING')} umut verici)"
                    )
            except Exception as exc:  # noqa: BLE001
                dag.journal(f"WEB_UI_SENTEZ {node.node_id}: hata ({exc})")
            finally:
                with synth_lock:
                    synth_active_nodes.discard(target_id)

        threading.Thread(target=_bg, name=f"bsd-synth-{target_id}", daemon=True).start()
        return {"started": True, "node_id": target_id, "message": f"{target_id} için çapraz fikir sentezi başlatıldı."}

    @app.get("/api/mathlib/search")
    def api_mathlib_search(q: str = "", limit: int = 12, scope: str = "all") -> dict[str, Any]:
        clean_q = (q or "").strip()
        lim = max(1, min(50, int(limit)))
        clean_scope = (scope or "all").strip().lower()
        if not clean_q:
            return {"query": "", "scope": clean_scope, "count": 0, "results": []}
        if clean_scope == "rh_grh":
            hits = mathlib_search.search_rh_grh_corpus(clean_q, limit=lim)
        elif clean_scope == "lean":
            hits = mathlib_search.search(
                clean_q,
                limit=lim,
                sources=BSDMathlibSearch.IMPORTABLE_LEAN_SOURCES,
            )
        else:
            hits = mathlib_search.search(clean_q, limit=lim)
        return {"query": clean_q, "scope": clean_scope, "count": len(hits), "results": hits}

    @app.get("/api/literature")
    def api_literature_list(node_id: str = "", q: str = "", limit: int = 40) -> dict[str, Any]:
        papers = literature_scout.list_papers(
            node_id=node_id.strip(),
            query=q.strip(),
            limit=max(1, min(100, int(limit))),
        )
        return {
            "count": len(papers),
            "total_cached": len(literature_scout.papers),
            "papers": papers,
        }

    @app.post("/api/literature/scout")
    def api_literature_scout(body: dict[str, Any]) -> dict[str, Any]:
        nid = str(body.get("node_id") or "").strip()
        custom_q = str(body.get("query") or "").strip()
        force = bool(body.get("force", False))
        if custom_q:
            return literature_scout.scout_query(custom_q, node_id=nid or "GLOBAL")
        if nid:
            dag = _get_dag()
            node = dag.get_node(nid)
            if node is None:
                raise HTTPException(status_code=404, detail=f"Bilinmeyen dugum: {nid}")
            return literature_scout.scout_for_node(
                node.node_id,
                node.title,
                node.lean_type,
                force=force,
            )
        raise HTTPException(status_code=400, detail="node_id veya query gerekli.")

    @app.get("/api/logs")
    def api_logs(lines: int = 160) -> dict[str, Any]:
        n = max(10, min(1000, int(lines)))

        def _tail(path: Path) -> str:
            if not path.exists():
                return ""
            try:
                all_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                return "\n".join(all_lines[-n:])
            except OSError:
                return ""

        return {
            "runner_log": _tail(runner_mgr.log_path),
            "classical_runner_log": _tail(classical_runner_mgr.log_path),
            "defter_md": _tail(r_dir / "defter.md"),
        }

    @app.post("/api/config")
    def api_config(req: RunnerConfigRequest) -> dict[str, Any]:
        cfg = runner_mgr.save_config(req.model_dump())
        return {"ok": True, "config": cfg}

    @app.post("/api/runner/start")
    def api_runner_start() -> dict[str, Any]:
        try:
            return runner_mgr.start(max_waves=0)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/runner/wave")
    def api_runner_wave() -> dict[str, Any]:
        try:
            return runner_mgr.start(max_waves=1)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/runner/stop")
    def api_runner_stop() -> dict[str, Any]:
        return runner_mgr.stop()

    @app.post("/api/classical_runner/start")
    def api_classical_runner_start() -> dict[str, Any]:
        try:
            return classical_runner_mgr.start(max_waves=0)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/classical_runner/wave")
    def api_classical_runner_wave() -> dict[str, Any]:
        try:
            return classical_runner_mgr.start(max_waves=1)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/classical_runner/stop")
    def api_classical_runner_stop() -> dict[str, Any]:
        return classical_runner_mgr.stop()

    @app.get("/api/supervisor")
    def api_supervisor_state() -> dict[str, Any]:
        return {
            **supervisor_mgr.status(),
            "history": supervisor_mgr.operator.load_history(limit=15),
        }

    @app.post("/api/supervisor/run")
    def api_supervisor_run(req: SupervisorRunRequest | None = None) -> dict[str, Any]:
        body = req or SupervisorRunRequest()
        if body.sync:
            return supervisor_mgr.run_once(trigger="manual", dry_run=body.dry_run)
        with supervisor_mgr._lock:
            if supervisor_mgr._running:
                return {"started": False, "already_running": True, **supervisor_mgr.status()}
        threading.Thread(
            target=lambda: supervisor_mgr.run_once(trigger="manual", dry_run=body.dry_run),
            name="bsd-supervisor-manual",
            daemon=True,
        ).start()
        return {"started": True, "message": "Akıllı Operatör denetimi başlatıldı.", **supervisor_mgr.status()}

    @app.get("/api/models/health")
    def api_models_health() -> dict[str, Any]:
        from reinmann.llm.registry import Registry
        reg = Registry()
        results: list[dict[str, Any]] = []
        for opt in MODEL_PROFILE_OPTIONS:
            sid = opt["id"]
            if sid == "auto":
                continue
            m = reg._create_from_slot(sid)
            if m is None:
                results.append({"slot": sid, "ok": False, "error": "Slot bulunamadi"})
                continue
            h = m.health()
            results.append({
                "slot": sid,
                "model_id": h.get("model_id", ""),
                "ok": bool(h.get("ok")),
                "error": h.get("error", ""),
            })
        return {"checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "models": results}

    return app


_DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' rx='14' fill='%23101935'/><text x='32' y='44' font-size='34' text-anchor='middle' fill='%234ea8ff' font-family='serif'>E</text></svg>" />
<title>İDRAK / REINMANN — BSD Otonom Araştırma Konsolu</title>
<style>
  :root {
    --bg: #0b1020;
    --panel: #131b31;
    --panel2: #192340;
    --border: #2a3960;
    --text: #e6edf8;
    --muted: #93a4c7;
    --accent: #4ea8ff;
    --green: #2ee59d;
    --amber: #ffbe3b;
    --red: #ff5c7a;
    --purple: #a78bfa;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.5;
  }
  header {
    background: linear-gradient(135deg, #101935, #182348);
    border-bottom: 1px solid var(--border);
    padding: 16px 24px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px;
  }
  .brand h1 { margin: 0; font-size: 1.25rem; letter-spacing: 0.3px; }
  .brand .sub { color: var(--muted); font-size: 0.85rem; margin-top: 2px; }
  .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  button {
    background: var(--panel2); color: var(--text); border: 1px solid var(--border);
    padding: 8px 14px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 0.85rem;
    transition: all 0.15s;
  }
  button:hover { border-color: var(--accent); background: #20305a; }
  button.primary { background: #1d6ef2; border-color: #3b82f6; }
  button.primary:hover { background: #2563eb; }
  button.danger { background: #6b1d30; border-color: var(--red); }
  button.danger:hover { background: #8c233c; }
  button.success { background: #125840; border-color: var(--green); }
  button.sm { padding: 4px 10px; font-size: 0.78rem; }
  select, input[type=text], input[type=number], textarea {
    background: #0d1428; color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 10px; font-size: 0.88rem;
  }
  .badge {
    display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px;
    border-radius: 999px; font-size: 0.78rem; font-weight: 700;
  }
  .badge.run { background: rgba(46,229,157,0.15); color: var(--green); border: 1px solid var(--green); }
  .badge.stop { background: rgba(255,92,122,0.15); color: var(--red); border: 1px solid var(--red); }
  .badge.open { background: rgba(78,168,255,0.15); color: var(--accent); border: 1px solid var(--accent); }
  .badge.reduced { background: rgba(167,139,250,0.15); color: var(--purple); border: 1px solid var(--purple); }
  .badge.closed { background: rgba(46,229,157,0.18); color: var(--green); border: 1px solid var(--green); }
  .badge.warn { background: rgba(255,190,59,0.15); color: var(--amber); border: 1px solid var(--amber); }

  .container { max-width: 1480px; margin: 0 auto; padding: 18px 24px 48px; }
  .stats-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px; margin-bottom: 18px;
  }
  .stat {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px;
  }
  .stat .k { color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.5px; }
  .stat .v { font-size: 1.35rem; font-weight: 700; margin-top: 4px; }
  .stat .s { color: var(--muted); font-size: 0.78rem; margin-top: 2px; word-break: break-word; }

  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }
  .tab { background: transparent; border: 1px solid transparent; color: var(--muted); padding: 8px 14px; border-radius: 8px; }
  .tab.active { background: var(--panel2); border-color: var(--accent); color: var(--text); }
  .view { display: none; }
  .view.active { display: block; }

  .grid-2 { display: grid; grid-template-columns: 1.25fr 1fr; gap: 16px; }
  @media (max-width: 1024px) { .grid-2 { grid-template-columns: 1fr; } }

  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 16px 18px; margin-bottom: 16px;
  }
  .card h2 { margin: 0 0 12px; font-size: 1.05rem; display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .card h3 { margin: 12px 0 6px; font-size: 0.9rem; color: var(--accent); }
  .box {
    background: #0d1428; border: 1px solid #223052; border-radius: 8px;
    padding: 10px 12px; margin: 6px 0 10px; white-space: pre-wrap; word-break: break-word; font-size: 0.88rem;
  }
  pre {
    background: #090e1c; border: 1px solid #202d4d; border-radius: 8px; padding: 12px;
    overflow-x: auto; font-size: 0.82rem; color: #cfe2ff; margin: 6px 0 10px;
    max-height: 420px; overflow-y: auto;
  }
  .list-item {
    border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 10px;
    background: var(--panel2); cursor: pointer; transition: border-color 0.15s;
  }
  .list-item:hover { border-color: var(--accent); }
  .list-item.selected { border-color: var(--green); box-shadow: 0 0 0 1px var(--green); }
  .meta-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 0.8rem; color: var(--muted); }
  .dropzone {
    border: 2px dashed var(--accent); border-radius: 12px; padding: 22px; text-align: center;
    background: rgba(78,168,255,0.06); cursor: pointer; margin-bottom: 12px;
  }
  .dropzone.dragover { background: rgba(46,229,157,0.12); border-color: var(--green); }
  .toast {
    position: fixed; bottom: 20px; right: 20px; background: #152447; color: var(--text);
    border: 1px solid var(--green); padding: 12px 18px; border-radius: 10px; display: none; z-index: 999;
    max-width: 420px; box-shadow: 0 8px 24px rgba(0,0,0,0.45);
  }
  .config-bar {
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 10px 14px; margin-bottom: 16px;
  }
  .modal-bg {
    position: fixed; inset: 0; background: rgba(0,0,0,0.7); display: none; align-items: center;
    justify-content: center; z-index: 1000; padding: 20px;
  }
  .modal {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    max-width: 920px; width: 100%; max-height: 85vh; display: flex; flex-direction: column; padding: 18px;
  }
  .modal pre { flex: 1; max-height: none; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>İDRAK / REINMANN — Birch &amp; Swinnerton-Dyer Otonom Araştırma Konsolu</h1>
    <div class="sub">Alpöge–Claude RH/GRH Kanıtı Destekli · 7 Kapılı Lean 4.33.1 Kernel Duvarı · Canlı Belge Enjeksiyonu</div>
  </div>
  <div class="controls">
    <span id="runBadge" class="badge stop">● YÜKLENİYOR</span>
    <span id="clsBadge" class="badge stop">● KLASİK DURDU</span>
    <span id="supBadge" class="badge open">● DENETÇİ HAZIR</span>
    <button class="success" onclick="runnerAction('start')">▶ 7/24 Başlat</button>
    <button class="primary" onclick="runnerAction('wave')">⚡ 1 Dalga Çalıştır</button>
    <button class="danger" onclick="runnerAction('stop')">⏹ Durdur</button>
    <button class="success" onclick="classicalRunnerAction('start')">▶ Klasik (Z.ai)</button>
    <button class="danger" onclick="classicalRunnerAction('stop')">⏹ Klasik Durdur</button>
    <button class="primary" onclick="triggerSupervisorRun()">🤖 Akıllı Denetim</button>
    <button onclick="refreshAll()">↻ Yenile</button>
  </div>
</header>

<div class="container">
  <div class="stats-grid">
    <div class="stat"><div class="k">Proof DAG</div><div class="v" id="stDag">-</div><div class="s" id="stDagSub">Açık / İndirgenen / Kapalı</div></div>
    <div class="stat"><div class="k">Doğrulanmış Lean Modülü</div><div class="v" id="stVer">0</div><div class="s">0 sorry · standart aksiyom</div></div>
    <div class="stat"><div class="k">Toplam Deneme / Kabul</div><div class="v" id="stAtt">0 / 0</div><div class="s" id="stModel">Aktif model: -</div></div>
    <div class="stat"><div class="k">Bilgi Tabanı &amp; Yüklemeler</div><div class="v" id="stDocs">0</div><div class="s" id="stDocsSub">Kullanıcı + RH/GRH</div></div>
    <div class="stat"><div class="k">Fikir Laboratuvarı</div><div class="v" id="stIdeas">0</div><div class="s" id="stIdeasSub">Aktif / Python / Çürütülen</div></div>
    <div class="stat"><div class="k">Kalp Atışı (Heartbeat)</div><div class="v" id="stHb">-</div><div class="s" id="stHbMsg">-</div></div>
  </div>

  <div class="config-bar">
    <label style="font-size:0.84rem;color:var(--muted);">Birincil Model:</label>
    <select id="cfgModel" style="min-width:290px;"></select>
    <label style="font-size:0.84rem;color:var(--muted);">Onarım (Lean Fix):</label>
    <select id="cfgRepair" style="min-width:210px;"></select>
    <label style="font-size:0.84rem;color:var(--muted);">Maks Tur:</label>
    <input id="cfgTurns" type="number" min="1" max="10" value="5" style="width:64px;" />
    <label style="font-size:0.84rem;color:var(--muted);">Bekleme (sn):</label>
    <input id="cfgPause" type="number" min="5" max="600" value="20" style="width:74px;" />
    <button class="primary sm" onclick="saveConfig()">Ayarları Kaydet</button>
    <span style="margin-left:auto;font-size:0.78rem;color:var(--muted);" id="lastRefresh">Son yenileme: -</span>
  </div>

  <div class="tabs">
    <button class="tab active" onclick="showTab('live', this)">🔴 En Son Ajan Ne Dedi?</button>
    <button class="tab" onclick="showTab('ideas', this)">💡 Fikir &amp; Sentez Laboratuvarı</button>
    <button class="tab" onclick="showTab('dag', this)">🌳 Proof DAG &amp; Hedefler</button>
    <button class="tab" onclick="showTab('docs', this)">📂 Dosya Yükle &amp; RH/GRH Bilgi Tabanı</button>
    <button class="tab" onclick="showTab('verified', this)">✅ Doğrulanmış Lean Kanıtları</button>
    <button class="tab" onclick="showTab('logs', this)">📜 Canlı Loglar &amp; Model Sağlığı</button>
  </div>

  <!-- TAB 1: LIVE / LATEST AGENT OUTPUT -->
  <div id="view-live" class="view active">
    <div class="grid-2">
      <div>
        <div class="card">
          <h2>
            <span>Canlı Ajan Durumu &amp; En Son Söylediği</span>
            <span id="livePhaseBadge" class="badge open">BEKLİYOR</span>
          </h2>
          <div id="liveActivityBody" style="color:var(--muted);">Henüz canlı ajan verisi yok. "▶ 7/24 Başlat" veya "⚡ 1 Dalga Çalıştır" ile başlatın.</div>
        </div>
        <div class="card" id="selectedAttemptCard" style="display:none;">
          <h2>
            <span id="selAttTitle">Seçilen Deneme Detayı</span>
            <button class="sm" onclick="document.getElementById('selectedAttemptCard').style.display='none'">Kapat</button>
          </h2>
          <div id="selAttBody"></div>
        </div>
      </div>
      <div>
        <div class="card">
          <h2><span>Son Araştırma Denemeleri</span><span class="meta-row" id="journalCount">0 kayıt</span></h2>
          <div id="journalList">Henüz kayıt yok.</div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 2: IDEA & CROSS-BRIDGE SYNTHESIS LAB -->
  <div id="view-ideas" class="view">
    <div class="grid-2">
      <div>
        <div class="card">
          <h2>⚡ İki Kaynağı Birleştir: Çapraz Fikir Sentezi Başlat</h2>
          <div style="font-size:0.84rem;color:var(--muted);margin-bottom:10px;">
            Ajan burada Lean derleme baskısı olmadan Alpöge RH/GRH külliyatı, kullanıcı belgeleri ve açık BSD hedefleri arasında köprü hipotezleri üretir; Python/SymPy ile dener ve Eleştirmen (Skeptic) filtresinden geçirir.
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <select id="synNodeSel" style="flex:1;min-width:240px;"></select>
            <button class="primary" onclick="triggerSynthesis()">⚡ Çapraz Fikir Üret</button>
          </div>
        </div>

        <div class="card">
          <h2>💡 Kendi Çapraz Fikrini / Köprü Stratejini Ekle</h2>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <select id="ideaNodeSel" style="flex:1;min-width:220px;"></select>
            <label style="display:flex;align-items:center;gap:6px;font-size:0.84rem;color:var(--muted);">
              <input id="ideaPin" type="checkbox" checked /> 📌 Önceliklendir ve Lean'de Dene
            </label>
          </div>
          <input id="ideaTitle" type="text" placeholder="Fikir başlığı (ör. GRH Chebotarev + Heegner yardımcı asalları)" style="width:100%;margin-bottom:8px;" />
          <input id="ideaSrcA" type="text" placeholder="Kaynak A (ör. Alpöge RH/GRH Teorem X veya Yüklenen Makale)" style="width:100%;margin-bottom:8px;" />
          <input id="ideaSrcB" type="text" placeholder="Kaynak B (ör. Kolyvagin sınıfı / Selmer rank sınırı)" style="width:100%;margin-bottom:8px;" />
          <textarea id="ideaMech" rows="3" placeholder="Köprü Mekanizması: Kaynak A ve Kaynak B'yi nasıl bağlayarak yeni ara lema çıkarıyorsun?" style="width:100%;margin-bottom:8px;"></textarea>
          <textarea id="ideaSketch" rows="3" placeholder="Önerilen Lean 4 alt hedef taslağı veya ispat omurgası (opsiyonel)" style="width:100%;margin-bottom:8px;"></textarea>
          <textarea id="ideaPy" rows="3" placeholder="Python/SymPy test kodu (opsiyonel — kaydedildiğinde anında çalıştırılır)" style="width:100%;margin-bottom:8px;font-family:monospace;"></textarea>
          <button class="success" onclick="submitHumanIdea()">💡 Fikri Laboratuvara Ekle</button>
        </div>
      </div>

      <div>
        <div class="card">
          <h2><span>🧠 Kalıcı Fikir &amp; Hipotez Panosu</span><span class="meta-row" id="ideasCountBadge">0 fikir</span></h2>
          <div id="ideasList" style="color:var(--muted);">Yükleniyor...</div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 3: PROOF DAG -->
  <div id="view-dag" class="view">
    <div class="card">
      <h2><span>Kökten Bağlı BSD Proof DAG (Zero-Escape)</span><span class="meta-row">Düğüm sabitleyip matematiksel ipucu ekleyebilirsiniz</span></h2>
      <div id="dagList">Yükleniyor...</div>
    </div>
  </div>

  <!-- TAB 3: UPLOAD & KNOWLEDGE -->
  <div id="view-docs" class="view">
    <div class="grid-2">
      <div>
        <div class="card">
          <h2>📤 Yeni Matematik Dosyası Yükle (Çalışırken Anında Görünür)</h2>
          <div id="dropzone" class="dropzone" onclick="document.getElementById('fileInput').click()">
            <div style="font-size:1.1rem;font-weight:700;margin-bottom:4px;">Dosyayı buraya sürükleyin veya tıklayın</div>
            <div style="font-size:0.82rem;color:var(--muted);">Desteklenenler: .pdf, .md, .txt, .tex, .lean, .json, .py, .csv (Maks 25 MB)</div>
            <input id="fileInput" type="file" style="display:none;" onchange="handleFileSelect(this.files)" />
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <input id="upTitle" type="text" placeholder="Başlık (opsiyonel)" style="flex:1;min-width:180px;" />
            <input id="upTags" type="text" placeholder="Etiketler (virgülle: bsd, paper, grh)" style="flex:1;min-width:180px;" />
            <select id="upPrio"><option value="high">Öncelik: Yüksek</option><option value="normal">Öncelik: Normal</option></select>
          </div>
          <div id="upStatus" style="font-size:0.84rem;color:var(--green);"></div>
        </div>

        <div class="card">
          <h2>📝 Hızlı Matematik Notu / Yönlendirme Ekle</h2>
          <input id="noteTitle" type="text" placeholder="Not başlığı (ör. Yeni Heegner yüksekliği fikri)" style="width:100%;margin-bottom:8px;" />
          <textarea id="noteContent" rows="5" placeholder="Teorem, makale özeti, LaTeX/Lean fikri veya ajana yönlendirme yazın..." style="width:100%;margin-bottom:8px;"></textarea>
          <div style="display:flex;gap:8px;align-items:center;">
            <input id="noteTags" type="text" placeholder="Etiketler (ör. heegner, rank2)" style="flex:1;" />
            <button class="primary" onclick="submitNote()">Notu Ajana Gönder</button>
          </div>
        </div>
      </div>

      <div>
        <div class="card">
          <h2>📚 Yüklü Kullanıcı Belgeleri</h2>
          <div id="userDocsList">Henüz yüklenmiş belge yok.</div>
        </div>
        <div class="card">
          <h2>🧠 Yerleşik Alpöge–Claude RH/GRH &amp; BSD Külliyatı</h2>
          <div id="builtinDocsList">Yükleniyor...</div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 4: VERIFIED LEAN -->
  <div id="view-verified" class="view">
    <div class="card">
      <h2>✅ Lean 4.33.1 Kernel Onaylı Modüller (BSD/Verified/)</h2>
      <div id="verifiedList">Yükleniyor...</div>
    </div>
  </div>

  <!-- TAB 5: LOGS & MODEL HEALTH -->
  <div id="view-logs" class="view">
    <div class="card">
      <h2>
        <span>🤖 Akıllı Operatör / Denetçi (Otonom DAG Denetimi)</span>
        <button class="primary sm" onclick="triggerSupervisorRun()">⚡ Şimdi Denetle</button>
      </h2>
      <div id="supDetailsBox" class="box">Henüz otonom denetim kaydı yok (her 45 dakikada otomatik çalışır).</div>
    </div>
    <div class="card">
      <h2>
        <span>Model İstatistikleri &amp; Sağlık Kontrolü</span>
        <button class="primary sm" onclick="checkModelsHealth()">🩺 Canlı Model Sağlık Testi</button>
      </h2>
      <div id="modelStatsBox" class="box">Henüz model istatistiği yok.</div>
      <div id="modelHealthBox" style="margin-top:8px;"></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <h2>📜 runner.log (Son 160 Satır)</h2>
        <pre id="runnerLogPre">(boş)</pre>
      </div>
      <div class="card">
        <h2>📓 defter.md (Kronolojik Araştırma İzi)</h2>
        <pre id="defterPre">(boş)</pre>
      </div>
    </div>
  </div>
</div>

<div id="toast" class="toast"></div>
<div id="modalBg" class="modal-bg" onclick="if(event.target===this) closeModal()">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
      <strong id="modalTitle">Belge Önizleme</strong>
      <button class="sm" onclick="closeModal()">Kapat</button>
    </div>
    <pre id="modalContent"></pre>
  </div>
</div>

<script>
let configLoaded = false;
let currentTab = 'live';
window._lastHtmlCache = {};

function setHtmlIfChanged(id, html) {
  const el = document.getElementById(id);
  if (!el) return;
  if (window._lastHtmlCache[id] === html) return;
  window._lastHtmlCache[id] = html;
  el.innerHTML = html;
}

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function toast(msg, isErr=false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isErr ? 'var(--red)' : 'var(--green)';
  el.style.display = 'block';
  setTimeout(() => { el.style.display = 'none'; }, 4200);
}
function showTab(name, btn) {
  currentTab = name;
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
  document.getElementById('view-' + name).classList.add('active');
  if (btn) btn.classList.add('active');
  refreshAll();
}
function closeModal() { document.getElementById('modalBg').style.display = 'none'; }
function openModal(title, content) {
  document.getElementById('modalTitle').textContent = title;
  document.getElementById('modalContent').textContent = content;
  document.getElementById('modalBg').style.display = 'flex';
}

async function api(url, opts={}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || ('HTTP ' + res.status));
  return data;
}

async function runnerAction(act) {
  try {
    const r = await api('/api/runner/' + act, { method: 'POST' });
    toast(r.message || 'İşlem tamamlandı.');
    refreshAll();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function classicalRunnerAction(act) {
  try {
    const r = await api('/api/classical_runner/' + act, { method: 'POST' });
    toast(r.message || 'Klasik koşucu güncellendi.');
    refreshAll();
  } catch (e) { toast('Klasik Hatası: ' + e.message, true); }
}

async function triggerSupervisorRun() {
  try {
    const r = await api('/api/supervisor/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ dry_run: false, sync: false })
    });
    toast(r.already_running ? 'Akıllı Operatör şu an zaten denetliyor...' : (r.message || 'Akıllı Operatör denetimi başlatıldı.'));
    refreshAll();
  } catch (e) { toast('Denetim Hatası: ' + e.message, true); }
}

async function saveConfig() {
  try {
    const body = {
      model_slot: document.getElementById('cfgModel').value,
      repair_slot: document.getElementById('cfgRepair').value,
      max_turns: parseInt(document.getElementById('cfgTurns').value || '5', 10),
      wave_pause_s: parseInt(document.getElementById('cfgPause').value || '20', 10),
      thinking_mode: 'auto'
    };
    await api('/api/config', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) });
    toast('Model ve tur ayarları kaydedildi (bir sonraki dalgada etkin).');
  } catch (e) { toast('Ayar hatası: ' + e.message, true); }
}

function renderLiveActivity(act, lastAtt, runnerRunning=true) {
  const badge = document.getElementById('livePhaseBadge');
  const box = document.getElementById('liveActivityBody');
  const src = (act && act.node_id) ? act : null;
  if (!src && !lastAtt) {
    badge.className = 'badge open'; badge.textContent = 'BEKLİYOR';
    setHtmlIfChanged('liveActivityBody', '<div style="color:var(--muted);">Henüz canlı ajan çıktısı yok. "▶ 7/24 Başlat" veya "⚡ 1 Dalga Çalıştır" düğmesine basın.</div>');
    return;
  }
  const st = src ? (src.state || 'RUNNING') : (lastAtt.accepted ? 'ACCEPTED' : 'DONE');
  const isStaleActive = (!runnerRunning) && (st === 'THINKING' || st === 'VERIFYING_IN_LEAN' || st === 'RUNNING' || st === 'IDEATING');
  badge.textContent = isStaleActive ? ('DURDURULDU (son: ' + st + ')') : st;
  badge.className = 'badge ' + (isStaleActive ? 'stop' : (st === 'ACCEPTED' ? 'closed' : (st.includes('REJECT') ? 'warn' : 'run')));

  const nodeId = src ? src.node_id : lastAtt.node_id;
  const nodeTitle = src ? (src.node_title || '') : (lastAtt.node_title || '');
  const model = src ? (src.served_model || src.target_model || '-') : (lastAtt.served_model || '-');
  const turnInfo = src ? `Tur ${src.turn || '-'}/${src.max_turns || '-'} (${src.role || ''})` : `${lastAtt.turns_used || 0} tur`;
  const idea = src ? (src.last_idea || '') : (lastAtt.last_idea || '');
  const rh = src ? (src.last_rh_bridge || '') : (lastAtt.last_rh_bridge || '');
  const udocs = src ? (src.last_user_docs || '') : (lastAtt.last_user_docs || '');
  const lean = src ? (src.last_lean_code || '') : (lastAtt.lean_code_excerpt || '');
  const pyOut = src ? (src.python_output || '') : '';
  const diag = src ? (src.last_diagnostic || '') : (lastAtt.rejection_detail || '');
  const stage = src ? (src.last_stage || '') : (lastAtt.stage_reached || '');
  const rcode = src ? (src.last_rejection_code || '') : (lastAtt.rejection_code || '');
  const updated = src ? (src.updated_at || '') : (lastAtt.timestamp_str || '');
  const subs = (src && src.subgoals) ? src.subgoals : [];

  let html = `<div class="meta-row" style="margin-bottom:10px;">
    <span class="badge open">${esc(nodeId)}</span>
    <span><b>Model:</b> ${esc(model)}</span>
    <span><b>Aşama:</b> ${esc(turnInfo)}</span>
    <span><b>Güncelleme:</b> ${esc(updated)}</span>
  </div>
  <div style="font-size:0.86rem;color:var(--muted);margin-bottom:8px;">${esc(nodeTitle)}</div>`;

  if (idea) html += `<h3>💡 Matematiksel Fikir ([IDEA])</h3><div class="box">${esc(idea)}</div>`;
  if (rh) html += `<h3>🔗 RH / GRH Köprüsü ([RH_GRH_BRIDGE])</h3><div class="box">${esc(rh)}</div>`;
  if (udocs) html += `<h3>📄 Kullanılan Kullanıcı Belgeleri ([USER_DOCS_USED])</h3><div class="box">${esc(udocs)}</div>`;
  if (subs && subs.length) {
    html += `<h3>🧩 Önerilen İndirgeme Alt Hedefleri (${subs.length})</h3><div class="box">` +
      subs.map((s,i)=>`${i+1}. [${esc(s.id)}] ${esc(s.title)}\n   ${esc(s.lean_type)}`).join('\n\n') + `</div>`;
  }
  if (pyOut) html += `<h3>🐍 Python Deney Defteri</h3><pre>${esc(pyOut)}</pre>`;
  if (lean) html += `<h3>📐 Lean 4.33.1 Kanıt Kodu</h3><pre>${esc(lean)}</pre>`;
  if (stage || diag) {
    html += `<h3>🛡️ Kernel Duvarı Sonucu: ${esc(stage)} / ${esc(rcode)}</h3><pre>${esc(diag || 'OK')}</pre>`;
  }
  setHtmlIfChanged('liveActivityBody', html);
}

async function openAttempt(aid) {
  try {
    const att = await api('/api/attempt/' + encodeURIComponent(aid));
    const card = document.getElementById('selectedAttemptCard');
    card.style.display = 'block';
    document.getElementById('selAttTitle').textContent = `${att.attempt_id} — ${att.node_id} (${att.accepted ? 'KABUL' : att.rejection_code})`;
    let html = `<div class="meta-row" style="margin-bottom:10px;">
      <span><b>Model:</b> ${esc(att.served_model)}</span>
      <span><b>Süre:</b> ${att.duration_s}s</span>
      <span><b>Token:</b> ${att.total_tokens}</span>
      <span><b>Zaman:</b> ${esc(att.timestamp_str)}</span>
    </div>`;
    for (const tr of (att.turn_history || [])) {
      html += `<div style="border-top:1px solid var(--border);padding-top:10px;margin-top:10px;">
        <div class="meta-row">
          <span class="badge ${tr.accepted ? 'closed' : 'warn'}">Tur ${tr.turn} · ${esc(tr.stage)} / ${esc(tr.rejection_code)}</span>
          <span>${esc(tr.role)} (${esc(tr.served_model)}) · ${tr.duration_s}s</span>
        </div>
        ${tr.idea ? `<h3>Fikir</h3><div class="box">${esc(tr.idea)}</div>` : ''}
        ${tr.rh_grh_bridge ? `<h3>RH/GRH Köprüsü</h3><div class="box">${esc(tr.rh_grh_bridge)}</div>` : ''}
        ${tr.user_docs_used ? `<h3>Belgeler</h3><div class="box">${esc(tr.user_docs_used)}</div>` : ''}
        ${tr.python_output ? `<h3>Python Çıktısı</h3><pre>${esc(tr.python_output)}</pre>` : ''}
        ${tr.lean_code ? `<h3>Lean 4</h3><pre>${esc(tr.lean_code)}</pre>` : ''}
        ${tr.rejection_detail ? `<h3>Teşhis</h3><pre>${esc(tr.rejection_detail)}</pre>` : ''}
      </div>`;
    }
    document.getElementById('selAttBody').innerHTML = html;
    card.scrollIntoView({ behavior: 'smooth' });
  } catch (e) { toast('Deneme açılamadı: ' + e.message, true); }
}

async function refreshState() {
  const s = await api('/api/state');
  const run = s.runner || {};
  const badge = document.getElementById('runBadge');
  if (run.running) {
    badge.className = 'badge run'; badge.textContent = '● ÇALIŞIYOR (PID ' + run.pid + ')';
  } else {
    badge.className = 'badge stop'; badge.textContent = '● DURDU';
  }
  const clsRun = s.classical_runner || {};
  const clsBadge = document.getElementById('clsBadge');
  if (clsBadge) {
    if (clsRun.running) {
      clsBadge.className = 'badge run'; clsBadge.textContent = '● KLASİK Z.AI (PID ' + clsRun.pid + ')';
    } else {
      clsBadge.className = 'badge stop'; clsBadge.textContent = '● KLASİK DURDU';
    }
  }
  const sup = s.supervisor || {};
  const supBadge = document.getElementById('supBadge');
  if (supBadge) {
    if (sup.running) {
      supBadge.className = 'badge warn'; supBadge.textContent = '● DENETÇİ ANALİZ EDİYOR';
    } else if (sup.health === 'INTERVENTION_NEEDED') {
      supBadge.className = 'badge reduced'; supBadge.textContent = '● DENETÇİ MÜDAHALE ETTİ';
    } else if (sup.health === 'HEALTHY') {
      supBadge.className = 'badge closed'; supBadge.textContent = '● DENETÇİ: SAĞLIKLI';
    } else {
      supBadge.className = 'badge open'; supBadge.textContent = '● DENETÇİ HAZIR';
    }
  }
  const dc = s.dag_counts || {};
  document.getElementById('stDag').textContent = `${dc.open||0} / ${dc.reduced||0} / ${dc.closed||0}`;
  document.getElementById('stVer').textContent = s.verified_count || 0;
  document.getElementById('stAtt').textContent = `${s.total_attempts||0} / ${s.accepted_attempts||0}`;
  const lastM = (s.latest_activity && s.latest_activity.served_model) || (s.last_attempt && s.last_attempt.served_model) || '-';
  document.getElementById('stModel').textContent = 'Son model: ' + lastM;
  document.getElementById('stDocs').textContent = `${s.user_docs_enabled||0} + ${s.builtin_docs_count||0}`;
  document.getElementById('stDocsSub').textContent = `${s.user_docs_enabled||0}/${s.user_docs_count||0} kullanıcı · ${s.builtin_docs_count||0} RH/GRH`;
  const ic = s.idea_lab_counts || {};
  document.getElementById('stIdeas').textContent = `${ic.active||0} / ${ic.total||0}`;
  document.getElementById('stIdeasSub').textContent = `${ic.promising||0} umut verici · ${ic.tested||0} Py OK · ${ic.refuted||0} çürütülen`;
  document.getElementById('stHb').textContent = run.heartbeat_age_s != null ? (run.heartbeat_age_s + ' sn önce') : 'Yok';
  document.getElementById('stHbMsg').textContent = run.heartbeat || '-';
  document.getElementById('lastRefresh').textContent = 'Son yenileme: ' + s.server_time;

  if (!configLoaded && s.model_options) {
    const sel1 = document.getElementById('cfgModel');
    const sel2 = document.getElementById('cfgRepair');
    sel1.innerHTML = s.model_options.map(o => `<option value="${esc(o.id)}">${esc(o.label)}</option>`).join('');
    sel2.innerHTML = s.model_options.filter(o => o.id !== 'auto').map(o => `<option value="${esc(o.id)}">${esc(o.label)}</option>`).join('');
    const cfg = run.config || {};
    sel1.value = cfg.model_slot || 'auto';
    sel2.value = cfg.repair_slot || 'explabs-deepseek-v4.1-flash-free';
    document.getElementById('cfgTurns').value = cfg.max_turns || 5;
    document.getElementById('cfgPause').value = cfg.wave_pause_s || 20;
    configLoaded = true;
  }

  renderLiveActivity(s.latest_activity, s.last_attempt, Boolean(run.running));

  // Model stats
  const ms = s.model_stats || {};
  const keys = Object.keys(ms);
  if (keys.length) {
    document.getElementById('modelStatsBox').textContent = keys.map(k => {
      const m = ms[k];
      const avg = m.calls ? (m.total_duration_s / m.calls).toFixed(1) : '0';
      return `${k.padEnd(42)} | çağrı=${m.calls} | kabul=${m.accepted} | derleme_hata=${m.compile_errors} | tok=${m.total_tokens} | ort=${avg}s`;
    }).join('\n');
  }
}

async function refreshJournal() {
  const j = await api('/api/journal?limit=30');
  document.getElementById('journalCount').textContent = j.count + ' kayıt';
  if (!j.attempts.length) {
    setHtmlIfChanged('journalList', '<div style="color:var(--muted);">Henüz tamamlanmış deneme yok.</div>');
    return;
  }
  const html = j.attempts.map(a => `
    <div class="list-item" onclick="openAttempt('${esc(a.attempt_id)}')">
      <div class="meta-row" style="justify-content:space-between;">
        <span><b>${esc(a.attempt_id)}</b> · <span style="color:var(--accent);">${esc(a.node_id)}</span></span>
        <span class="badge ${a.accepted ? 'closed' : 'warn'}">${a.accepted ? 'KABUL' : esc(a.rejection_code)}</span>
      </div>
      <div style="font-size:0.84rem;margin:6px 0;">${esc((a.last_idea || a.rejection_detail || '').slice(0, 220))}</div>
      <div class="meta-row">
        <span>Model: ${esc(a.served_model || '-')}</span>
        <span>Tur: ${a.turns_used}</span>
        <span>Süre: ${a.duration_s}s</span>
        <span>${esc(a.timestamp_str || '')}</span>
      </div>
    </div>
  `).join('');
  setHtmlIfChanged('journalList', html);
}

window._dagHints = {};

async function refreshDag() {
  const d = await api('/api/dag');
  window._dagHints = {};
  const html = (d.nodes || []).map(n => {
    window._dagHints[n.node_id] = n.human_hint || '';
    const cls = n.status === 'CLOSED' ? 'closed' : (n.status === 'REDUCED' ? 'reduced' : 'open');
    const pad = Math.min(n.depth || 0, 5) * 18;
    const draftInfo = n.best_partial_draft ? ` · Taslak: ${n.best_partial_draft.error_count} hata` : '';
    return `<div class="list-item" style="margin-left:${pad}px;cursor:default;">
      <div class="meta-row" style="justify-content:space-between;">
        <div>
          <span class="badge ${cls}">${esc(n.status)}</span>
          <b style="margin-left:6px;">${esc(n.node_id)}</b>
          ${n.pinned ? '<span class="badge warn" style="margin-left:6px;">📌 ÖNCELİKLİ</span>' : ''}
        </div>
        <div style="display:flex;gap:6px;">
          ${n.status === 'OPEN' ? `<button class="sm" onclick="pinNode('${esc(n.node_id)}', ${!n.pinned})">${n.pinned ? 'Sabitlemeyi Kaldır' : '📌 Önceliklendir'}</button>` : ''}
          <button class="sm" onclick="editHint('${esc(n.node_id)}')">💡 İpucu</button>
        </div>
      </div>
      <div style="margin:6px 0 4px;font-size:0.9rem;">${esc(n.title)}</div>
      <pre style="margin:4px 0;padding:8px;max-height:110px;">${esc(n.lean_type)}</pre>
      <div class="meta-row">
        <span>Derinlik: ${n.depth}</span>
        <span>Deneme: ${n.attempts}${draftInfo}</span>
        ${n.last_rejection ? `<span>Son red: ${esc(n.last_rejection)}</span>` : ''}
        ${n.reduction_theorem ? `<span>İndirgeme: ${esc(n.reduction_theorem)}</span>` : ''}
        ${n.closed_theorem ? `<span style="color:var(--green);">Kapatan: ${esc(n.closed_theorem)}</span>` : ''}
      </div>
      ${n.human_hint ? `<div class="box" style="margin-top:8px;border-color:var(--amber);"><b>İnsan İpucu:</b> ${esc(n.human_hint)}</div>` : ''}
    </div>`;
  }).join('');
  setHtmlIfChanged('dagList', html);
}

async function pinNode(nid, pinned) {
  try {
    await api('/api/dag/' + encodeURIComponent(nid) + '/pin', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ pinned })
    });
    toast(pinned ? `${nid} önceliklendirildi.` : `${nid} sabitlemesi kaldırıldı.`);
    refreshDag();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function editHint(nid) {
  const cur = (window._dagHints && window._dagHints[nid]) || '';
  const hint = prompt(`${nid} için ajana verilecek matematiksel ipucu / yönlendirme:`, cur);
  if (hint === null) return;
  try {
    await api('/api/dag/' + encodeURIComponent(nid) + '/hint', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ hint })
    });
    toast('İpucu kaydedildi; ajan bir sonraki saldırıda görecek.');
    refreshDag();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function refreshDocs() {
  const data = await api('/api/knowledge');
  const docs = data.documents || [];
  const users = docs.filter(d => d.source_kind === 'USER_UPLOAD' || d.source_kind === 'USER_NOTE');
  const builtins = docs.filter(d => !users.includes(d));

  const userHtml = !users.length
    ? '<div style="color:var(--muted);">Henüz kullanıcı belgesi yüklenmedi. Sol taraftan dosya yükleyebilir veya not ekleyebilirsiniz.</div>'
    : users.map(d => `
      <div class="list-item" style="cursor:default;">
        <div class="meta-row" style="justify-content:space-between;">
          <div>
            <span class="badge ${d.enabled ? 'closed' : 'stop'}">${d.enabled ? 'AKTİF' : 'PASİF'}</span>
            <b style="margin-left:6px;">${esc(d.title)}</b>
          </div>
          <div style="display:flex;gap:6px;">
            <button class="sm" onclick="previewDoc('${esc(d.doc_id)}')">👁 Önizle</button>
            <button class="sm" onclick="toggleDoc('${esc(d.doc_id)}', ${!d.enabled})">${d.enabled ? 'Pasifleştir' : 'Aktifleştir'}</button>
            <button class="sm danger" onclick="deleteDoc('${esc(d.doc_id)}')">Sil</button>
          </div>
        </div>
        <div style="font-size:0.82rem;color:var(--muted);margin:5px 0;">${esc(d.summary)}</div>
        <div class="meta-row">
          <span>Dosya: ${esc(d.filename)}</span>
          <span>${d.char_count} karakter</span>
          <span>Ajan kullanımı: ${d.times_referenced || 0} kez</span>
          <span>${esc(d.uploaded_at)}</span>
        </div>
      </div>
    `).join('');
  setHtmlIfChanged('userDocsList', userHtml);

  const builtinHtml = builtins.map(d => `
    <div class="list-item" onclick="previewDoc('${esc(d.doc_id)}')">
      <div class="meta-row" style="justify-content:space-between;">
        <b>${esc(d.title)}</b>
        <span class="badge open">${esc(d.source_kind)}</span>
      </div>
      <div style="font-size:0.8rem;color:var(--muted);margin-top:4px;">${esc(d.summary)}</div>
    </div>
  `).join('');
  setHtmlIfChanged('builtinDocsList', builtinHtml);
}

async function previewDoc(did) {
  try {
    const r = await api('/api/knowledge/' + encodeURIComponent(did));
    openModal(`${r.meta.title} (${r.meta.filename})`, r.content || '(boş)');
  } catch (e) { toast('Belge okunamadı: ' + e.message, true); }
}
async function toggleDoc(did, enabled) {
  await api('/api/knowledge/' + encodeURIComponent(did) + '/toggle', {
    method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ enabled })
  });
  toast(enabled ? 'Belge ajan için aktifleştirildi.' : 'Belge pasifleştirildi.');
  refreshDocs();
}
async function deleteDoc(did) {
  if (!confirm('Bu belge silinsin mi?')) return;
  await api('/api/knowledge/' + encodeURIComponent(did), { method: 'DELETE' });
  toast('Belge silindi.');
  refreshDocs();
}

function handleFileSelect(files) {
  if (!files || !files.length) return;
  const f = files[0];
  if (f.size === 0) { toast('Boş dosya yüklenemez.', true); return; }
  if (f.size > 25 * 1024 * 1024) { toast('Dosya boyutu 25 MB sınırını aşıyor.', true); return; }
  const reader = new FileReader();
  document.getElementById('upStatus').textContent = `Yükleniyor: ${f.name}...`;
  reader.onload = async () => {
    try {
      const b64 = String(reader.result || '').split(',')[1] || '';
      const tags = (document.getElementById('upTags').value || '').split(',').map(x => x.trim()).filter(Boolean);
      const body = {
        filename: f.name,
        content_base64: b64,
        title: document.getElementById('upTitle').value || '',
        tags,
        priority: document.getElementById('upPrio').value || 'high',
      };
      const res = await api('/api/upload', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) });
      document.getElementById('upStatus').textContent = `✓ Yüklendi: ${res.document.filename} (${res.document.char_count} karakter) — Ajan bir sonraki turda otomatik görecek!`;
      document.getElementById('upTitle').value = '';
      document.getElementById('fileInput').value = '';
      toast('Dosya yüklendi ve ajan bilgi tabanına eklendi!');
      refreshDocs(); refreshState();
    } catch (e) {
      document.getElementById('upStatus').textContent = '';
      toast('Yükleme hatası: ' + e.message, true);
    }
  };
  reader.readAsDataURL(f);
}

async function submitNote() {
  const title = document.getElementById('noteTitle').value.trim();
  const content = document.getElementById('noteContent').value.trim();
  const tags = (document.getElementById('noteTags').value || '').split(',').map(x => x.trim()).filter(Boolean);
  if (!title || !content) { toast('Başlık ve içerik gerekli.', true); return; }
  try {
    await api('/api/notes', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ title, content, tags, priority: 'high' }) });
    document.getElementById('noteTitle').value = '';
    document.getElementById('noteContent').value = '';
    toast('Matematik notu eklendi! Ajan bir sonraki turda okuyacak.');
    refreshDocs(); refreshState();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function refreshVerified() {
  const v = await api('/api/verified');
  if (!v.modules.length) {
    setHtmlIfChanged('verifiedList', '<div style="color:var(--muted);">Henüz terfi edilmiş modül yok. Ajan ilk doğrulanmış indirgeme veya teoremi kapattığında burada görünecek.</div>');
    return;
  }
  const html = v.modules.map(m => `
    <div class="list-item" style="cursor:default;">
      <div class="meta-row" style="justify-content:space-between;">
        <b>${esc(m.module_name)}</b>
        <span class="badge closed">${esc(m.claimed_target || 'VERIFIED')}</span>
      </div>
      <div style="font-size:0.84rem;color:var(--green);margin:4px 0;">${esc((m.theorem_signatures || []).join(' ; '))}</div>
      <pre>${esc(m.source || '')}</pre>
    </div>
  `).join('');
  setHtmlIfChanged('verifiedList', html);
}

function updateLogPre(id, text) {
  const el = document.getElementById(id);
  if (!el) return;
  if (el.textContent === text) return;
  const prevTop = el.scrollTop;
  const prevHeight = el.scrollHeight;
  const atBottom = (prevHeight - prevTop - el.clientHeight) <= 24;
  el.textContent = text;
  if (atBottom && prevHeight > el.clientHeight) {
    el.scrollTop = el.scrollHeight;
  } else {
    el.scrollTop = Math.min(prevTop, Math.max(0, el.scrollHeight - el.clientHeight));
  }
}

async function refreshLogs() {
  const l = await api('/api/logs?lines=160');
  updateLogPre('runnerLogPre', l.runner_log || '(log boş)');
  updateLogPre('defterPre', l.defter_md || '(defter boş)');
  await refreshSupervisor();
}

async function refreshSupervisor() {
  try {
    const sup = await api('/api/supervisor');
    const el = document.getElementById('supDetailsBox');
    if (!el) return;
    const hist = (sup.history || []).slice().reverse().slice(0, 6);
    const lines = [
      `Durum: ${sup.running ? 'ANALİZ EDİYOR' : (sup.health || 'HAZIR')} | Son denetim: ${sup.last_audit_at || '-'} | Model: ${sup.served_model || '-'} | Sonraki otomatik: ${sup.next_due_in_s || 0}s`,
      `Özet: ${sup.summary || '-'}`,
    ];
    if (hist.length) {
      lines.push('', '--- Son Denetim Kayıtları ---');
      for (const h of hist) {
        const acts = (h.applied_actions || []).map(a => `${a.action}:${a.node_id || ''}`).join(', ') || 'NOOP';
        lines.push(`[${h.timestamp_str || '-'}] ${h.health || '?'} (${h.served_model || '-'}${h.dry_run ? ', DRY-RUN' : ''}) -> ${acts} | ${String(h.summary || '').slice(0, 140)}`);
      }
    }
    el.textContent = lines.join('\n');
  } catch (e) { console.error(e); }
}

async function checkModelsHealth() {
  const box = document.getElementById('modelHealthBox');
  box.innerHTML = '<div class="box">Model katalogları sorgulanıyor...</div>';
  try {
    const r = await api('/api/models/health');
    box.innerHTML = '<div class="box">' + r.models.map(m =>
      `${m.ok ? '✅' : '❌'} ${m.slot.padEnd(26)} (${m.model_id || '-'}) ${m.ok ? 'ERİŞİLEBİLİR' : ('HATA: ' + m.error)}`
    ).join('\n') + '</div>';
  } catch (e) { box.innerHTML = '<div class="box">Hata: ' + esc(e.message) + '</div>'; }
}

let ideaSelectorsLoaded = false;

async function populateIdeaNodeSelectors() {
  try {
    const d = await api('/api/dag');
    const opens = (d.nodes || []).filter(n => n.status === 'OPEN');
    const opts = opens.map(n => `<option value="${esc(n.node_id)}">${esc(n.node_id)} — ${esc((n.title||'').slice(0, 64))}</option>`).join('');
    const syn = document.getElementById('synNodeSel');
    const add = document.getElementById('ideaNodeSel');
    if (syn) syn.innerHTML = opts || '<option value="">Açık düğüm yok</option>';
    if (add) add.innerHTML = '<option value="GLOBAL">GLOBAL (Tüm BSD hedeflerine açık)</option>' + opts;
    ideaSelectorsLoaded = true;
  } catch (e) { console.error(e); }
}

async function refreshIdeas() {
  if (!ideaSelectorsLoaded) await populateIdeaNodeSelectors();
  const res = await api('/api/ideas');
  const c = res.counts || {};
  document.getElementById('ideasCountBadge').textContent = `${c.total||0} fikir (${c.active||0} aktif, ${c.refuted||0} çürütülen)`;
  const list = res.ideas || [];
  if (!list.length) {
    setHtmlIfChanged('ideasList', '<div style="color:var(--muted);">Henüz fikir üretilmedi. Sol taraftan ⚡ Çapraz Fikir Üret düğmesine basabilirsiniz.</div>');
    return;
  }
  const html = list.map(i => {
    const stCls = (i.status === 'PROVED' || i.status === 'TESTED') ? 'closed' : (i.status === 'REFUTED' ? 'stop' : (i.status === 'PINNED' ? 'warn' : 'open'));
    const skCls = i.skeptic_verdict === 'PROMISING' ? 'closed' : (i.skeptic_verdict === 'REFUTED' ? 'stop' : 'warn');
    const pyBadge = i.python_passed === true ? '<span class="badge closed">🐍 Python OK</span>' : (i.python_passed === false ? '<span class="badge stop">🐍 Python HATA</span>' : '');
    const hist = (i.attempt_history || []).map(h => `• ${esc(h.attempt_id)} [${h.accepted ? 'KABUL' : esc(h.rejection_code)}]: ${esc((h.lesson||'').slice(0,180))}`).join('\n');
    return `<div class="list-item" style="cursor:default;">
      <div class="meta-row" style="justify-content:space-between;">
        <div>
          <span class="badge ${stCls}">${esc(i.status)}</span>
          <span class="badge ${skCls}" style="margin-left:4px;">Skeptic: ${esc(i.skeptic_verdict)}</span>
          ${pyBadge}
          <b style="margin-left:6px;">${esc(i.title)}</b>
        </div>
        <div style="display:flex;gap:6px;">
          ${i.status !== 'PROVED' ? `<button class="sm" onclick="pinIdea('${esc(i.idea_id)}', ${i.status !== 'PINNED'})">${i.status === 'PINNED' ? 'Sabiti Kaldır' : "📌 Lean'de Dene"}</button>` : ''}
          ${i.status !== 'REFUTED' ? `<button class="sm" onclick="refuteIdea('${esc(i.idea_id)}')">🚫 Çürüt</button>` : ''}
          <button class="sm danger" onclick="deleteIdea('${esc(i.idea_id)}')">🗑</button>
        </div>
      </div>
      <div class="meta-row" style="margin:6px 0;">
        <span><b>ID:</b> ${esc(i.idea_id)}</span>
        <span><b>Hedef:</b> ${esc(i.node_id)}</span>
        <span><b>Kaynak:</b> ${esc(i.origin)} (${esc(i.served_model || '-')})</span>
        <span><b>Puan:</b> ${i.score}</span>
      </div>
      <div class="box"><b>Kaynak A:</b> ${esc(i.source_a)}\n<b>Kaynak B:</b> ${esc(i.source_b)}\n<b>Köprü Mekanizması:</b> ${esc(i.bridge_mechanism)}</div>
      ${i.proposed_lemma_sketch ? `<pre style="max-height:140px;">${esc(i.proposed_lemma_sketch)}</pre>` : ''}
      ${i.skeptic_critique ? `<div style="font-size:0.84rem;color:var(--amber);margin:4px 0;"><b>Skeptic Değerlendirmesi:</b> ${esc(i.skeptic_critique)}</div>` : ''}
      ${i.python_output ? `<pre style="max-height:140px;">${esc(i.python_output)}</pre>` : ''}
      ${hist ? `<div class="box" style="font-size:0.8rem;"><b>Lean Deneme Geçmişi:</b>\n${hist}</div>` : ''}
    </div>`;
  }).join('');
  setHtmlIfChanged('ideasList', html);
}

async function triggerSynthesis() {
  const nid = document.getElementById('synNodeSel').value;
  try {
    const r = await api('/api/ideas/synthesize', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ node_id: nid })
    });
    toast(r.message || 'Çapraz fikir sentezi başlatıldı (arka planda çalışıyor).');
    setTimeout(refreshIdeas, 4000);
  } catch (e) { toast('Sentez hatası: ' + e.message, true); }
}

async function submitHumanIdea() {
  const title = document.getElementById('ideaTitle').value.trim();
  const bridge_mechanism = document.getElementById('ideaMech').value.trim();
  if (!title || !bridge_mechanism) { toast('Fikir başlığı ve köprü mekanizması yazın.', true); return; }
  try {
    await api('/api/ideas', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        node_id: document.getElementById('ideaNodeSel').value || 'GLOBAL',
        title,
        source_a: document.getElementById('ideaSrcA').value.trim() || 'İnsan araştırmacı',
        source_b: document.getElementById('ideaSrcB').value.trim() || 'BSD hedefi',
        bridge_mechanism,
        proposed_lemma_sketch: document.getElementById('ideaSketch').value.trim(),
        python_code: document.getElementById('ideaPy').value,
        pinned: document.getElementById('ideaPin').checked
      })
    });
    document.getElementById('ideaTitle').value = '';
    document.getElementById('ideaSrcA').value = '';
    document.getElementById('ideaSrcB').value = '';
    document.getElementById('ideaMech').value = '';
    document.getElementById('ideaSketch').value = '';
    document.getElementById('ideaPy').value = '';
    toast('Fikir kaydedildi ve Python testi çalıştırıldı!');
    refreshIdeas(); refreshState();
  } catch (e) { toast('Fikir ekleme hatası: ' + e.message, true); }
}

async function pinIdea(id, pinned) {
  try {
    await api('/api/ideas/' + encodeURIComponent(id) + '/pin', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ pinned })
    });
    toast(pinned ? "Fikir önceliklendirildi; bir sonraki Lean saldırısında kullanılacak." : 'Sabit kaldırıldı.');
    refreshIdeas();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function refuteIdea(id) {
  const reason = prompt('Çürütme nedeni (opsiyonel):', 'Karşı örnek / döngüsel');
  if (reason === null) return;
  try {
    await api('/api/ideas/' + encodeURIComponent(id) + '/refute', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ reason })
    });
    toast('Fikir çürütüldü ve kara listeye alındı.');
    refreshIdeas();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function deleteIdea(id) {
  if (!confirm('Bu fikri silmek istediğinizden emin misiniz?')) return;
  try {
    await api('/api/ideas/' + encodeURIComponent(id), { method: 'DELETE' });
    toast('Fikir silindi.');
    refreshIdeas();
  } catch (e) { toast('Hata: ' + e.message, true); }
}

async function refreshAll() {
  try {
    await refreshState();
    if (currentTab === 'live') await refreshJournal();
    if (currentTab === 'ideas') await refreshIdeas();
    if (currentTab === 'dag') await refreshDag();
    if (currentTab === 'docs') await refreshDocs();
    if (currentTab === 'verified') await refreshVerified();
    if (currentTab === 'logs') await refreshLogs();
  } catch (e) { console.error(e); }
}

// Drag & Drop wiring
const dz = document.getElementById('dropzone');
dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('dragover'); });
dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
dz.addEventListener('drop', e => { e.preventDefault(); dz.classList.remove('dragover'); handleFileSelect(e.dataTransfer.files); });

refreshAll();
setInterval(refreshAll, 5000);
</script>
</body>
</html>
"""
