"""
src/reinmann/experiments/bsd_supervisor.py — Autonomous Smart Supervisor & Operator for the 24/7 BSD Engine.

Periodically (or on-demand) audits the BSD Proof DAG using a frontier reasoning model
(`R:SUPERVISOR`: Kimi K3.1 Pro -> Ergo 1.0 -> GPT-6 Luna -> Gemini 4 Hydrogen -> Step-5 Preview)
to catch mathematically false / overly narrow reductions, inject targeted Mathlib 4.33.1 hints
onto stuck OPEN leaves, or prioritize near-closing leaves — strictly bounded by Python-enforced
safety guardrails (never touches protected roots or CLOSED nodes).
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from reinmann.core.response import split_think
from reinmann.experiments.bsd_explorer import BSDResearchJournal
from reinmann.experiments.bsd_kernel_engine import BSDKernelSubmissionWall
from reinmann.experiments.bsd_proof_dag import BSDProofDAG
from reinmann.llm.base import Request
from reinmann.verify.process_guard import atomic_write_text_safe

PROTECTED_NODE_IDS: frozenset[str] = frozenset({"ROOT_WEAK_BSD", "ROOT_STRONG_BSD"})
MAX_PRUNES_PER_AUDIT = 2
MAX_PINS_PER_AUDIT = 1
MAX_HINTS_PER_AUDIT = 4


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    """Extracts a top-level JSON object from model output after stripping think blocks."""
    text = (raw or "").strip()
    if not text:
        return None
    _thinking, body, _has_think = split_think(text)
    cleaned = (body or text).strip()

    import re

    candidates: list[str] = []
    for m in re.finditer(r"```(?:json)?\s*\n([\s\S]*?)```", cleaned, flags=re.IGNORECASE):
        inner = m.group(1).strip()
        if inner.startswith("{"):
            candidates.append(inner)

    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    decoder = json.JSONDecoder()
    for src in (cleaned, text):
        idx = 0
        while True:
            pos = src.find("{", idx)
            if pos == -1:
                break
            try:
                obj, end = decoder.raw_decode(src, pos)
                if isinstance(obj, dict):
                    return obj
                idx = max(pos + 1, end)
            except Exception:
                idx = pos + 1
    return None


class BSDSupervisorOperator:
    """Frontier-model auditor with strict Python guardrails over BSDProofDAG."""

    def __init__(
        self,
        dag: BSDProofDAG,
        journal: BSDResearchJournal,
        reports_dir: Path,
        wall: BSDKernelSubmissionWall | None = None,
    ) -> None:
        self.dag = dag
        self.journal = journal
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.wall = wall
        self.log_path = self.reports_dir / "supervisor_log.jsonl"
        self.state_path = self.reports_dir / "supervisor_state.json"

    def _has_owned_closed_descendant(self, parent_id: str) -> bool:
        """Checks whether `parent_id` owns any CLOSED descendant (matching `prune_reduction` ownership)."""
        seen: set[str] = {parent_id}
        parent = self.dag.nodes.get(parent_id)
        if parent is None:
            return False
        queue: list[str] = list(parent.child_ids or [])
        while queue:
            cid = queue.pop(0)
            if cid in seen:
                continue
            cn = self.dag.nodes.get(cid)
            if cn is None or cn.parent_id not in seen:
                continue
            if cn.status == "CLOSED":
                return True
            seen.add(cid)
            for gc in cn.child_ids or []:
                if gc not in seen:
                    queue.append(gc)
            for cand in self.dag.nodes.values():
                if cand.parent_id in seen and cand.node_id not in seen:
                    queue.append(cand.node_id)
        return False

    def load_history(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.log_path.exists():
            return []
        out: list[dict[str, Any]] = []
        try:
            for line in self.log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        out.append(obj)
                except Exception:
                    continue
        except OSError:
            return []
        if limit > 0:
            return out[-int(limit) :]
        return out

    def load_state(self) -> dict[str, Any]:
        if self.state_path.exists():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
        return {
            "status": "IDLE",
            "health": "UNKNOWN",
            "summary": "Henüz otonom denetim çalıştırılmadı.",
            "last_audit_at": "",
            "served_model": "",
            "applied_actions": [],
            "rejected_actions": [],
            "dry_run": False,
        }

    def build_audit_prompt(self) -> tuple[str, str]:
        self.dag.reload()
        counts = self.dag.counts()
        recent_attempts = self.journal.load_attempts(limit=60)
        attempts_by_node: dict[str, list[dict[str, Any]]] = {}
        for att in recent_attempts:
            nid = str(att.get("node_id") or "")
            if nid:
                attempts_by_node.setdefault(nid, []).append(att)

        reduced_lines: list[str] = []
        for nid in self.dag.node_order:
            n = self.dag.nodes.get(nid)
            if n is None or n.status != "REDUCED" or nid in PROTECTED_NODE_IDS:
                continue
            child_desc: list[str] = []
            for cid in n.child_ids or []:
                cn = self.dag.nodes.get(cid)
                if cn is None:
                    child_desc.append(f"    - {cid}: <MISSING>")
                    continue
                ownership = "OWNED" if cn.parent_id == nid else f"SHARED(parent={cn.parent_id})"
                child_desc.append(
                    f"    - {cid} [{cn.status}, {ownership}, attempts={cn.attempts}, failed={cn.failed_attempts}]: "
                    f"{cn.lean_type[:320]}"
                )
            reduced_lines.append(
                f"- REDUCED `{nid}` (depth={n.depth}, thm={n.reduction_theorem}):\n"
                f"  type: {n.lean_type[:380]}\n"
                + ("\n".join(child_desc) if child_desc else "    - (no children)")
            )

        open_nodes = [
            self.dag.nodes[nid]
            for nid in self.dag.node_order
            if nid in self.dag.nodes and self.dag.nodes[nid].status == "OPEN"
        ]
        struggling = [n for n in open_nodes if n.failed_attempts >= 3 or n.attempts >= 4]
        selected_open = struggling if struggling else open_nodes[:8]
        if len(selected_open) < 8:
            seen_open = {n.node_id for n in selected_open}
            for n in open_nodes:
                if n.node_id not in seen_open:
                    selected_open.append(n)
                    seen_open.add(n.node_id)
                if len(selected_open) >= 8:
                    break

        open_lines: list[str] = []
        for n in selected_open:
            errs: list[str] = []
            for att in reversed(attempts_by_node.get(n.node_id, [])[-2:]):
                errs.append(
                    f"    * {att.get('attempt_id')} [{att.get('rejection_code')} / {att.get('served_model')}]: "
                    f"{str(att.get('rejection_detail') or '').replace(chr(10), ' ')[:240]}"
                )
            draft_err = ""
            if isinstance(n.best_partial_draft, dict):
                draft_err = f", best_draft_errs={n.best_partial_draft.get('error_count')}"
            open_lines.append(
                f"- OPEN `{n.node_id}` (depth={n.depth}, attempts={n.attempts}, failed={n.failed_attempts}, "
                f"pinned={n.pinned}{draft_err}):\n"
                f"  type: {n.lean_type[:360]}\n"
                + (f"  current_hint: {n.human_hint[:280]}\n" if n.human_hint else "")
                + ("\n".join(errs) if errs else "    * (no recent journal attempts)")
            )

        hist_lines: list[str] = []
        for h in self.load_history(limit=5):
            hist_lines.append(
                f"- [{h.get('timestamp_str')}] health={h.get('health')} dry_run={h.get('dry_run')} "
                f"applied={len(h.get('applied_actions', []))} summary={str(h.get('summary') or '')[:200]}"
            )

        sys_prompt = (
            "You are the Autonomous Mathematical Supervisor & Operator for a Lean 4.33.1 formalization project "
            "targeting the Birch and Swinnerton-Dyer (BSD) Conjecture.\n"
            "Your job is NOT to write full Lean proofs, but to audit the live Proof DAG for:\n"
            "1. Mathematically FALSE or overly narrow REDUCED branches (e.g., splitting a weak/meromorphic hypothesis "
            "into a subgoal requiring `AnalyticAt C L 1` without `∃ L', L' =ᶠ[𝓝[≠] 1] L ∧ AnalyticAt C L' 1`, since "
            "`Function.update L 1 999` preserves `HasMeromorphicContinuation` & `meromorphicOrderAt L 1` but destroys "
            "`AnalyticAt C L 1`; or vacuous/contradictory universalizations). Only recommend PRUNE_REDUCTION when "
            "you can exhibit a concrete mathematical counterexample or explain why an OWNED child subgoal is provably false.\n"
            "2. Stuck OPEN leaves needing crisp Mathlib 4.33.1 / Lean 4 tactical hints (`SET_HINT`), avoiding repeating prior hints.\n"
            "3. Near-closing OPEN leaves (`best_draft_errs <= 2`) worth prioritizing (`PIN_NODE`).\n\n"
            "STRICT RULES:\n"
            "- NEVER touch `ROOT_WEAK_BSD` or `ROOT_STRONG_BSD` with `PRUNE_REDUCTION`.\n"
            "- Output ONLY a single valid JSON object matching this schema:\n"
            "{\n"
            '  "health": "HEALTHY | INTERVENTION_NEEDED",\n'
            '  "summary": "short diagnosis",\n'
            '  "actions": [\n'
            "    {\n"
            '      "action": "PRUNE_REDUCTION | SET_HINT | PIN_NODE | UNPIN_NODE | NOOP",\n'
            '      "node_id": "EXACT_NODE_ID",\n'
            '      "counterexample": "concrete counterexample if PRUNE_REDUCTION",\n'
            '      "reason": "why this action is warranted",\n'
            '      "hint": "actionable mathematical/Mathlib 4.33.1 guidance"\n'
            "    }\n"
            "  ]\n"
            "}"
        )

        user_prompt = (
            f"=== DAG SNAPSHOT ({_now_str()}) ===\n"
            f"Counts: open={counts.get('open', 0)}, reduced={counts.get('reduced', 0)}, "
            f"closed={counts.get('closed', 0)}, total={counts.get('total', 0)}, "
            f"open_dynamic_leaves={counts.get('open_dynamic_leaves', 0)}\n\n"
            "=== REDUCED NODES (AUDIT FOR MATHEMATICAL SOUNDNESS) ===\n"
            + ("\n".join(reduced_lines) if reduced_lines else "(none)")
            + "\n\n=== OPEN / STRUGGLING NODES ===\n"
            + ("\n".join(open_lines) if open_lines else "(none)")
            + "\n\n=== RECENT SUPERVISOR AUDITS (DO NOT REPEAT IDENTICAL HINTS) ===\n"
            + ("\n".join(hist_lines) if hist_lines else "(none)")
            + "\n\nInspect carefully and return ONLY the JSON verdict."
        )
        return sys_prompt, user_prompt

    def _persist_report(self, report: dict[str, Any], *, dry_run: bool) -> None:
        try:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(report, ensure_ascii=False) + "\n")
        except OSError:
            pass

        state_payload = {
            "status": "OK" if report.get("health") != "PARSE_ERROR" else "PARSE_ERROR",
            "health": report.get("health", "UNKNOWN"),
            "summary": report.get("summary", ""),
            "last_audit_at": report.get("timestamp_str", _now_str()),
            "served_model": report.get("served_model", ""),
            "duration_s": report.get("duration_s", 0.0),
            "trigger": report.get("trigger", "manual"),
            "dry_run": bool(dry_run),
            "applied_actions": report.get("applied_actions", []),
            "rejected_actions": report.get("rejected_actions", []),
        }
        atomic_write_text_safe(
            self.state_path,
            json.dumps(state_payload, ensure_ascii=False, indent=2),
        )
        if not dry_run:
            applied = report.get("applied_actions", [])
            act_summary = ", ".join(f"{a.get('action')}:{a.get('node_id')}" for a in applied) or "NOOP"
            self.dag.journal(
                f"SUPERVISOR [{report.get('health', '?')}] ({report.get('served_model', '?')}): "
                f"{act_summary} — {str(report.get('summary') or '')[:180]}"
            )

    def audit_once(
        self,
        model: Any,
        *,
        dry_run: bool = False,
        trigger: str = "scheduled",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        sys_prompt, user_prompt = self.build_audit_prompt()
        served_model = str(getattr(model, "model_id", "") or "unknown")
        raw_text = ""

        try:
            ex, usage = model.generate(
                Request(
                    prompt=user_prompt,
                    system=sys_prompt,
                    temperature=0.2,
                    num_predict=4096,
                )
            )
            served_model = str(getattr(usage, "served_model", "") or served_model)
            raw_text = str(getattr(ex, "raw", "") or getattr(ex, "cleaned", "") or getattr(ex, "content", "") or "")
        except Exception as exc:  # noqa: BLE001
            report = {
                "timestamp": time.time(),
                "timestamp_str": _now_str(),
                "trigger": trigger,
                "dry_run": bool(dry_run),
                "served_model": served_model,
                "duration_s": round(time.perf_counter() - t0, 2),
                "health": "ERROR",
                "summary": f"Model cagrisi basarisiz: {exc}",
                "applied_actions": [],
                "rejected_actions": [],
                "raw_excerpt": "",
            }
            self._persist_report(report, dry_run=dry_run)
            return report

        parsed = _extract_json_object(raw_text)
        if parsed is None:
            report = {
                "timestamp": time.time(),
                "timestamp_str": _now_str(),
                "trigger": trigger,
                "dry_run": bool(dry_run),
                "served_model": served_model,
                "duration_s": round(time.perf_counter() - t0, 2),
                "health": "PARSE_ERROR",
                "summary": "Denetci modeli gecerli JSON cikti uretmedi.",
                "applied_actions": [],
                "rejected_actions": [],
                "raw_excerpt": raw_text[:1200],
            }
            self._persist_report(report, dry_run=dry_run)
            return report

        health = str(parsed.get("health") or "HEALTHY").strip().upper()
        summary = str(parsed.get("summary") or "").strip()[:600]
        raw_actions = parsed.get("actions") if isinstance(parsed.get("actions"), list) else []

        self.dag.reload()
        applied_actions: list[dict[str, Any]] = []
        rejected_actions: list[dict[str, Any]] = []
        prunes_done = 0
        pins_done = 0
        hints_done = 0

        for item in raw_actions:
            if not isinstance(item, dict):
                continue
            action = str(item.get("action") or "").strip().upper()
            node_id = str(item.get("node_id") or "").strip()
            counterexample = str(item.get("counterexample") or "").strip()
            reason = str(item.get("reason") or "").strip()
            hint = str(item.get("hint") or "").strip()

            def _reject(guard_reason: str) -> None:
                rejected_actions.append({
                    "action": action,
                    "node_id": node_id,
                    "guard_reason": guard_reason,
                })

            if action == "NOOP":
                applied_actions.append({"action": "NOOP", "node_id": node_id, "reason": reason[:240]})
                continue

            if action == "PRUNE_REDUCTION":
                if node_id in PROTECTED_NODE_IDS:
                    _reject("PROTECTED_ROOT")
                    continue
                node = self.dag.nodes.get(node_id)
                if node is None:
                    _reject("NODE_NOT_FOUND")
                    continue
                if node.status != "REDUCED":
                    _reject(f"STATUS_NOT_REDUCED:{node.status}")
                    continue
                if node.depth < 1:
                    _reject("DEPTH_LT_1")
                    continue
                if prunes_done >= MAX_PRUNES_PER_AUDIT:
                    _reject("MAX_PRUNES_EXCEEDED")
                    continue
                if self._has_owned_closed_descendant(node_id):
                    _reject("HAS_OWNED_CLOSED_DESCENDANT")
                    continue
                if len(counterexample) < 12 and len(reason) < 15:
                    _reject("INSUFFICIENT_JUSTIFICATION")
                    continue

                prune_msg = f"[SUPERVISOR:{served_model}] {reason or counterexample}".strip()
                if counterexample and reason:
                    prune_msg = f"[SUPERVISOR:{served_model}] {reason} | Karsi ornek: {counterexample}"
                removed: list[str] = []
                if not dry_run:
                    removed = self.dag.prune_reduction(node_id, reason=prune_msg[:400])
                    if len(hint) >= 10:
                        self.dag.set_human_hint(node_id, hint[:1200])
                prunes_done += 1
                applied_actions.append({
                    "action": "PRUNE_REDUCTION",
                    "node_id": node_id,
                    "removed_children": removed,
                    "reason": prune_msg[:300],
                    "hint_set": len(hint) >= 10,
                })
                continue

            if action == "SET_HINT":
                node = self.dag.nodes.get(node_id)
                if node is None:
                    _reject("NODE_NOT_FOUND")
                    continue
                if node.status != "OPEN":
                    _reject(f"STATUS_NOT_OPEN:{node.status}")
                    continue
                if hints_done >= MAX_HINTS_PER_AUDIT:
                    _reject("MAX_HINTS_EXCEEDED")
                    continue
                if len(hint) < 15:
                    _reject("HINT_TOO_SHORT")
                    continue
                if not dry_run:
                    self.dag.set_human_hint(node_id, hint[:1200])
                hints_done += 1
                applied_actions.append({
                    "action": "SET_HINT",
                    "node_id": node_id,
                    "hint": hint[:300],
                })
                continue

            if action in ("PIN_NODE", "UNPIN_NODE"):
                node = self.dag.nodes.get(node_id)
                if node is None:
                    _reject("NODE_NOT_FOUND")
                    continue
                if node.status != "OPEN":
                    _reject(f"STATUS_NOT_OPEN:{node.status}")
                    continue
                if action == "PIN_NODE" and pins_done >= MAX_PINS_PER_AUDIT:
                    _reject("MAX_PINS_EXCEEDED")
                    continue
                if not dry_run:
                    self.dag.pin_node(node_id, pinned=(action == "PIN_NODE"))
                if action == "PIN_NODE":
                    pins_done += 1
                applied_actions.append({
                    "action": action,
                    "node_id": node_id,
                    "reason": reason[:200],
                })
                continue

            _reject("UNKNOWN_ACTION")

        report = {
            "timestamp": time.time(),
            "timestamp_str": _now_str(),
            "trigger": trigger,
            "dry_run": bool(dry_run),
            "served_model": served_model,
            "duration_s": round(time.perf_counter() - t0, 2),
            "health": health,
            "summary": summary,
            "applied_actions": applied_actions,
            "rejected_actions": rejected_actions,
        }
        self._persist_report(report, dry_run=dry_run)
        return report


class SupervisorManager:
    """Periodic background + on-demand orchestrator for BSDSupervisorOperator."""

    def __init__(
        self,
        dag_path: Path,
        journal: BSDResearchJournal,
        reports_dir: Path,
        wall: BSDKernelSubmissionWall | None = None,
        *,
        is_active_fn: Callable[[], bool] | None = None,
        interval_s: float = 2700.0,
        enable_scheduler: bool = True,
    ) -> None:
        self.dag_path = Path(dag_path)
        self.journal = journal
        self.reports_dir = Path(reports_dir)
        self.wall = wall
        self.operator = BSDSupervisorOperator(
            BSDProofDAG(self.dag_path),
            self.journal,
            self.reports_dir,
            wall=self.wall,
        )
        self._is_active_fn = is_active_fn
        self._interval_s = max(60.0, float(interval_s))
        self._enable_scheduler = bool(enable_scheduler)
        self._lock = threading.RLock()
        self._running = False
        self._enabled = True
        self._last_run_ts = time.time()
        self._cached_status: dict[str, Any] = self.operator.load_state()
        self._thread: threading.Thread | None = None
        if self._enable_scheduler:
            t = threading.Thread(target=self._loop, name="bsd-supervisor-loop", daemon=True)
            self._thread = t
            t.start()

    def _resolve_model(self) -> Any:
        from reinmann.llm.registry import Registry

        reg = Registry()
        return reg.model("R:SUPERVISOR") or reg.model("R:MATHEMATICIAN")

    def _loop(self) -> None:
        while self._enable_scheduler:
            time.sleep(20.0)
            try:
                if not self._enabled or self._running:
                    continue
                active = bool(self._is_active_fn()) if self._is_active_fn is not None else False
                if not active:
                    continue
                if (time.time() - self._last_run_ts) >= self._interval_s:
                    self.run_once(trigger="scheduled", dry_run=False)
            except Exception:  # noqa: BLE001
                pass

    def status(self) -> dict[str, Any]:
        with self._lock:
            next_due = max(0.0, self._interval_s - (time.time() - self._last_run_ts))
            return {
                **self._cached_status,
                "running": self._running,
                "enabled": self._enabled,
                "interval_s": int(self._interval_s),
                "next_due_in_s": int(round(next_due)),
            }

    def run_once(
        self,
        *,
        trigger: str = "manual",
        dry_run: bool = False,
        model: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                return {"already_running": True, "status": "RUNNING"}
            self._running = True
        try:
            resolved_model = model if model is not None else self._resolve_model()
            if resolved_model is None:
                report = {
                    "timestamp": time.time(),
                    "timestamp_str": _now_str(),
                    "trigger": trigger,
                    "dry_run": bool(dry_run),
                    "served_model": "",
                    "duration_s": 0.0,
                    "health": "ERROR",
                    "summary": "R:SUPERVISOR modeli cozulemedi.",
                    "applied_actions": [],
                    "rejected_actions": [],
                }
            else:
                self.operator.dag = BSDProofDAG(self.dag_path)
                report = self.operator.audit_once(
                    resolved_model,
                    dry_run=dry_run,
                    trigger=trigger,
                )
            with self._lock:
                self._cached_status = self.operator.load_state()
                self._last_run_ts = time.time()
            return report
        finally:
            with self._lock:
                self._running = False
