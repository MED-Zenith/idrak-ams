"""Comprehensive unit & integration tests for the BSD Zero-Escape Autonomous Research System."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reinmann.core.response import Extracted, ParseStatus
from reinmann.experiments.bsd_explorer import (
    BSDResearchJournal,
    BSDZeroEscapeExplorer,
    _SURRENDER_RE,
    _extract_field,
    _extract_mode,
    _extract_subgoals,
)
from reinmann.experiments.bsd_kernel_engine import BSDKernelSubmissionWall, BSDTarget, _canon_statement
from reinmann.experiments.bsd_proof_dag import BSDProofDAG, MAX_STALE_DRAFT_FAILURES
from reinmann.experiments.p_vs_np_v6_kernel_engine import StatementTamperError, WallSubmissionResult
from reinmann.knowledge.bsd_knowledge import BSDKnowledgeStore
from reinmann.llm.base import Usage
from reinmann.web.bsd_dashboard import create_bsd_dashboard_app

EXTERNAL_RH_CORPUS = Path(__file__).resolve().parents[3] / "alpoge-riemann-hipotezi"
needs_rh_corpus = pytest.mark.skipif(
    not EXTERNAL_RH_CORPUS.exists(),
    reason="external Alpoge RH corpus workspace not present (standalone checkout)",
)


def _make_fake_lean_dir(tmp_path: Path) -> Path:
    ldir = tmp_path / "bsd_lean"
    (ldir / "BSD" / "Verified").mkdir(parents=True, exist_ok=True)
    (ldir / "BSD" / "Candidates").mkdir(parents=True, exist_ok=True)
    (ldir / "Statement.lean").write_text("namespace Statement\ndef WeakBSDAll : Prop := True\nend Statement\n", encoding="utf-8")
    (ldir / "Challenge.lean").write_text("import Statement\n", encoding="utf-8")
    (ldir / "lakefile.toml").write_text('name = "BSD"\n', encoding="utf-8")
    (ldir / "BSD" / "Core.lean").write_text("import Statement\nnamespace BSD.Core\nend BSD.Core\n", encoding="utf-8")
    return ldir


# ---------------------------------------------------------------------------
# 1. BSDKnowledgeStore tests (built-in RH/GRH + live user uploads)
# ---------------------------------------------------------------------------
@needs_rh_corpus
def test_knowledge_store_discovers_builtin_rh_and_handles_uploads(tmp_path: Path) -> None:
    store = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    all_docs = store.list_documents(include_builtin=True)
    builtin_ids = {d["doc_id"] for d in all_docs if d["source_kind"].startswith("BUILTIN")}
    # Real Alpöge–Claude RH/GRH files exist in workspace
    assert "RH_ALPOGE_NOTLAR" in builtin_ids
    assert "RH_LEAN_STATEMENTS" in builtin_ids

    # Upload a markdown note file
    doc = store.upload_file(
        filename="heegner_rank2_idea.md",
        raw_bytes=b"# Rank 2 Heegner Idea\nUse Gross-Zagier + GRH effective Chebotarev primes.",
        title="Heegner Rank 2 Note",
        tags=["heegner", "grh"],
        priority="high",
    )
    assert doc.doc_id.startswith("USER_")
    assert doc.char_count > 30
    assert doc.enabled is True

    # Context immediately includes uploaded file content
    ctx = store.build_agent_prompt_context(node_title="Weak BSD", node_lean_type="Statement.WeakBSDAll")
    assert "USER-UPLOADED RESEARCH DOCUMENTS" in ctx
    assert "Heegner Rank 2 Note" in ctx
    assert "Gross-Zagier + GRH effective Chebotarev" in ctx
    assert "ALPÖGE–CLAUDE RH/GRH PROOF" in ctx

    # Reference tracking
    cited = store.record_references(f"We apply {doc.doc_id} ({doc.filename}) in step 1.")
    assert doc.doc_id in cited
    meta, content = store.get_document(doc.doc_id)
    assert meta is not None and meta["times_referenced"] == 1
    assert "Gross-Zagier" in content

    # Disabling hides it from agent context immediately
    store.toggle_document(doc.doc_id, False)
    ctx2 = store.build_agent_prompt_context(node_title="Weak BSD")
    assert "Gross-Zagier + GRH effective Chebotarev" not in ctx2

    # Deleting removes it cleanly
    assert store.delete_document(doc.doc_id) is True
    assert store.get_document(doc.doc_id) == (None, "")


def test_knowledge_store_upload_edge_cases(tmp_path: Path) -> None:
    store = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    with pytest.raises(ValueError, match="Bos dosya"):
        store.upload_file(filename="empty.md", raw_bytes=b"")
    with pytest.raises(ValueError, match="Desteklenmeyen dosya uzantisi"):
        store.upload_file(filename="evil.exe", raw_bytes=b"MZ123")
    with pytest.raises(ValueError, match="Baslik ve icerik bos olamaz"):
        store.add_note(title="  ", content="hello")

    note = store.add_note(title="Kolyvagin Trick", content="Bounding Sha via GRH Chebotarev.", tags=["sha"])
    assert note.source_kind == "USER_NOTE"
    assert "sha" in note.tags


# ---------------------------------------------------------------------------
# 2. BSDProofDAG tests (no deadlock, migration, drafts, MP propagation)
# ---------------------------------------------------------------------------
def test_dag_migrates_legacy_deadlocked_file_and_never_deadlocks(tmp_path: Path) -> None:
    dag_path = tmp_path / "goal_dag.json"
    # Write legacy deadlocked 5-node DAG
    legacy = {
        "nodes": {
            "ROOT_WEAK_BSD": {"node_id": "ROOT_WEAK_BSD", "title": "w", "lean_type": "_root_.Statement.WeakBSDAll", "status": "OPEN", "failed_attempts": 3},
            "SEED_STRONG_IMPLIES_WEAK": {"node_id": "SEED_STRONG_IMPLIES_WEAK", "title": "s", "lean_type": "True", "status": "OPEN", "failed_attempts": 4},
        }
    }
    dag_path.write_text(json.dumps(legacy), encoding="utf-8")

    dag = BSDProofDAG(dag_path)
    assert "SEED_HASSE_WEIL_RAT" in dag.nodes
    assert "SEED_WEAK_BSD_GIVEN_CONT" in dag.nodes
    assert dag.nodes["ROOT_WEAK_BSD"].status == "REDUCED"
    assert dag.nodes["ROOT_WEAK_BSD"].reduction_theorem == "BSD.Core.weak_bsd_of_continuation_and_order"

    # Even after many failures, acquire_open_nodes NEVER returns empty / never enters permanent BEKLEME
    for _ in range(12):
        picked = dag.acquire_open_nodes(1)
        assert len(picked) == 1
        dag.record_failed_attempt(
            picked[0].node_id,
            lean_code="import Statement\n",
            diagnostics="file.lean:1:0: error: boom",
            stage="GATE_3_LAKE_BUILD",
            rejection_code="LEAN_COMPILE_ERROR",
            attempt_id="A1",
        )
    assert len(dag.acquire_open_nodes(1)) == 1

    # Pinning prioritizes a node immediately
    dag.pin_node("SEED_MORDELL_WEIL_RAT", True)
    assert dag.acquire_open_nodes(1)[0].node_id == "SEED_MORDELL_WEIL_RAT"


def test_dag_best_partial_draft_and_stale_reset(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    dag.record_failed_attempt(
        nid,
        lean_code="import Statement\ntheorem t : True := trivial",
        diagnostics="a.lean:2:1: error: e1\na.lean:3:1: error: e2",
        stage="GATE_3_LAKE_BUILD",
        rejection_code="LEAN_COMPILE_ERROR",
        attempt_id="ATT1",
    )
    n = dag.get_node(nid)
    assert n is not None and n.best_partial_draft is not None
    assert n.best_partial_draft["error_count"] == 2

    # Repeated worse failures trigger stale reset cleanly
    for i in range(MAX_STALE_DRAFT_FAILURES):
        dag.record_failed_attempt(
            nid,
            lean_code="bad",
            diagnostics="e1: error: x\ne2: error: y\ne3: error: z",
            stage="GATE_3_LAKE_BUILD",
            rejection_code="LEAN_COMPILE_ERROR",
            attempt_id=f"ATT_BAD_{i}",
        )
    assert dag.get_node(nid).best_partial_draft is None


def test_dag_kernel_mp_propagation_closes_reduced_parent(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    # Mark both children of ROOT_WEAK_BSD closed
    dag.mark_closed("SEED_HASSE_WEIL_RAT", "BSD.Verified.V_1", "BSD.Verified.V_1.hasse_weil_rat")
    dag.mark_closed("SEED_WEAK_BSD_GIVEN_CONT", "BSD.Verified.V_2", "BSD.Verified.V_2.weak_bsd_ord")

    submitted_codes: list[str] = []

    class FakeWall:
        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            submitted_codes.append(lean_code)
            return WallSubmissionResult(
                accepted=True,
                stage_reached="GATE_7_PROMOTED",
                promoted_module="BSD.Verified.V_AutoMP",
                chosen_theorem=kwargs["target_theorem_name"],
                claimed_target=kwargs["challenge_target"],
                breakthrough_halt=kwargs["millennium_halt"],
                breakthrough_dir="/tmp/breakthrough",
            )

    props = dag.propagate(FakeWall())  # type: ignore[arg-type]
    assert len(props) == 1
    assert props[0].breakthrough_halt is True
    assert dag.nodes["ROOT_WEAK_BSD"].status == "CLOSED"
    assert "_root_.BSD.Core.weak_bsd_of_continuation_and_order" in submitted_codes[0]
    assert "_root_.BSD.Verified.V_1.hasse_weil_rat" in submitted_codes[0]


# ---------------------------------------------------------------------------
# 3. BSDKernelSubmissionWall static & contract gates
# ---------------------------------------------------------------------------
def test_wall_static_gates_and_immutability(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")

    # Immutability check triggers on wrong SHA
    with pytest.raises(StatementTamperError):
        BSDKernelSubmissionWall(lean_dir=ldir, expected_statement_sha256="0" * 64)

    # Gate 2 checks
    for bad_code, expect_code in [
        ("", "GATE2_EMPTY_CODE"),
        ("import Challenge\ntheorem t : True := trivial", "GATE2_IMPORT_CHALLENGE_FORBIDDEN"),
        ("import Statement\nnamespace Statement\ntheorem t : True := trivial\nend Statement", "GATE2_FORBIDDEN_NAMESPACE"),
        ("import Statement\nnamespace BSD.Core\ntheorem t : True := trivial\nend BSD.Core", "GATE2_FORBIDDEN_NAMESPACE"),
        ("import Statement\ntheorem t : True := by sorry", "GATE2_FORBIDDEN_ESCAPE_HATCH"),
        ("import Statement\naxiom cheat : False", "GATE2_FORBIDDEN_ESCAPE_HATCH"),
        ("import Statement\ntheorem t : True := ...", "GATE2_FORBIDDEN_ESCAPE_HATCH"),
    ]:
        ok, code, _msg = wall._static_escape_hatch_scan(bad_code)
        assert not ok and code == expect_code

    # target=None must NOT crash with AttributeError
    r_none = wall.submit("import Statement\ntheorem t : True := trivial", target=None)
    assert not r_none.accepted
    assert r_none.rejection_code == "UNANCHORED_SUBMISSION_FORBIDDEN"

    # _expand_bsd_imports expands bare `import BSD`
    expanded = wall._expand_bsd_imports("import Statement\nimport BSD\ntheorem t : True := trivial\n")
    assert "import BSD.Core" in expanded
    assert "\nimport BSD\n" not in expanded


def test_wall_reduction_spec_and_anti_vacuity_prechecks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    monkeypatch.setattr(wall, "ensure_initialized", lambda: None)

    # 1-child punt rejected
    r1 = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="N1",
        node_type_expr="_root_.Statement.WeakBSDAll",
        subgoals=[{"id": "S1", "title": "one", "lean_type": "∀ E, True"}],
    )
    assert not r1.accepted and r1.rejection_code == "INVALID_SUBGOAL_COUNT"

    # Parent restatement rejected
    r2 = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="N1",
        node_type_expr="_root_.Statement.WeakBSDAll",
        subgoals=[
            {"id": "S1", "title": "same", "lean_type": "_root_.Statement.WeakBSDAll"},
            {"id": "S2", "title": "other", "lean_type": "∀ (E : WeierstrassCurve.Affine ℚ), True"},
        ],
    )
    assert not r2.accepted and r2.rejection_code == "REDUCTION_TRIVIAL_RESTATEMENT"

    # Off-domain ground arithmetic rejected
    r3 = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="N1",
        node_type_expr="_root_.Statement.WeakBSDAll",
        subgoals=[
            {"id": "S1", "title": "ground", "lean_type": "2 + 2 = 4"},
            {"id": "S2", "title": "other", "lean_type": "3 + 3 = 6"},
        ],
    )
    assert not r3.accepted and r3.rejection_code == "OFF_DOMAIN_SUBGOAL"

    # ASCII/Unicode respelling of the parent does not evade the restatement check
    parent_uni = "∀ (E : WeierstrassCurve.Affine ℚ), E.IsElliptic → True"
    r4 = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="N1",
        node_type_expr=parent_uni,
        subgoals=[
            {"id": "S1", "title": "same_ascii", "lean_type": "∀(E : WeierstrassCurve.Affine ℚ), E.IsElliptic -> True"},
            {"id": "S2", "title": "other", "lean_type": "∀ (x : ℕ), x + 0 = x"},
        ],
    )
    assert not r4.accepted and r4.rejection_code == "REDUCTION_TRIVIAL_RESTATEMENT"

    # ASCII/Unicode respelling does not evade the duplicate-subgoal check
    r5 = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="N1",
        node_type_expr="_root_.Statement.WeakBSDAll",
        subgoals=[
            {"id": "S1", "title": "a", "lean_type": "∀ (E : WeierstrassCurve.Affine ℚ), E.IsElliptic → True"},
            {"id": "S2", "title": "b", "lean_type": "∀(E : WeierstrassCurve.Affine ℚ), E.IsElliptic -> True"},
        ],
    )
    assert not r5.accepted and r5.rejection_code == "DUPLICATE_SUBGOAL_IN_REDUCTION"


def test_canon_statement_preserves_distinct_applications() -> None:
    assert _canon_statement("∀ (n:ℕ), n+0 = n") == _canon_statement("∀(n : ℕ), n+0 = n")
    assert _canon_statement("P -> Q") == _canon_statement("P → Q")
    assert _canon_statement("forall x, P x") == _canon_statement("∀ x, P x")
    # Whitespace between identifiers is semantic (application vs identifier); must not vanish.
    assert _canon_statement("f x") != _canon_statement("fx")
    assert _canon_statement("P a b") != _canon_statement("P ab")


# ---------------------------------------------------------------------------
# 4. BSDZeroEscapeExplorer tests (anti-surrender, live uploads, repair switch)
# ---------------------------------------------------------------------------
def test_explorer_anti_surrender_and_live_upload_injection(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    note = knowledge.add_note(title="UniqueSpectralLemma2026", content="Apply twisted Rallis norm ratio on E/Q.")

    prompts_seen: list[str] = []

    class FakePrimaryModel:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def __init__(self) -> None:
            self.calls = 0

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            prompts_seen.append(req.prompt)
            self.calls += 1
            if self.calls == 1:
                # Simulate lazy surrender without Lean code
                txt = "[IDEA]: This is an open millennium problem and cannot be proved without sorry.\n"
                return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(prompt_tokens=100, completion_tokens=40, served_model="moonshotai/kimi-k3.1-pro")
            txt = (
                f"[IDEA]: Applying {note.doc_id} to decompose Hasse-Weil.\n"
                "[RH_GRH_BRIDGE]: Uses effective Chebotarev from Alpöge GRH.\n"
                f"[USER_DOCS_USED]: {note.doc_id}\n"
                "[MODE]: DIRECT_CLOSE\n"
                "```lean\nimport Statement\nnamespace BSD.Verified.Mock\ntheorem t : True := trivial\nend BSD.Verified.Mock\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(prompt_tokens=100, completion_tokens=80, served_model="moonshotai/kimi-k3.1-pro")

    class FakeRepairModel:
        model_id = "baidu/ernie-5.5-flash-preview:free"
        family = "ernie"

        def __init__(self) -> None:
            self.calls = 0

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            self.calls += 1
            txt = (
                f"[IDEA]: Recovered using {note.doc_id} without surrendering.\n"
                f"[USER_DOCS_USED]: {note.doc_id}\n"
                "[MODE]: DIRECT_CLOSE\n"
                "```lean\nimport Statement\nnamespace BSD.Verified.Rec\ntheorem fixed_t : True := trivial\nend BSD.Verified.Rec\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(prompt_tokens=80, completion_tokens=60, served_model="baidu/ernie-5.5-flash-preview:free")

    class FakeWall:
        def build_context_summary(self) -> str:
            return "=== MOCK CONTEXT ==="

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            if "fixed_t" in lean_code:
                return WallSubmissionResult(
                    accepted=True,
                    stage_reached="GATE_7_PROMOTED",
                    promoted_module="BSD.Verified.V_Test",
                    chosen_theorem="BSD.Verified.Rec.fixed_t",
                    claimed_target=kwargs["node_id"],
                )
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail="test.lean:1:0: error: syntax",
            )

    primary = FakePrimaryModel()
    repair = FakeRepairModel()
    explorer = BSDZeroEscapeExplorer(FakeWall(), dag, journal, knowledge)  # type: ignore[arg-type]

    res = explorer.run_node_attempt(
        primary,
        attempt_id="TEST_A1",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=3,
        repair_model=repair,
    )
    assert res["accepted"] is True
    assert repair.calls >= 1  # Instant anti-surrender recovery triggered!
    assert "UniqueSpectralLemma2026" in prompts_seen[0]
    assert "twisted Rallis norm ratio" in prompts_seen[0]
    assert note.doc_id in res["cited_user_doc_ids"]
    assert dag.nodes["SEED_HASSE_WEIL_RAT"].status == "CLOSED"
    assert journal.read_live_activity()["state"] == "ACCEPTED"
    assert len(journal.load_attempts()) == 1


def test_surrender_regex_and_field_parsers() -> None:
    from reinmann.core.response import extract
    from reinmann.experiments.bsd_explorer import _extract_full_body
    from reinmann.experiments.p_vs_np_v6_kernel_engine import _extract_tagged_block

    assert _SURRENDER_RE.search("This is an open problem and unprovable in Lean.")
    assert _SURRENDER_RE.search("A sorry-free direct proof is not available.")
    assert _SURRENDER_RE.search("Bu problem kanıtlanamaz.")
    assert not _SURRENDER_RE.search("We reduce WeakBSDAll to modularity and Gross-Zagier.")

    sample = (
        "<think>Deep reasoning on Hasse-Weil and GRH...</think>\n"
        "[IDEA]: Split WeakBSD via modularity.\n"
        "[RH_GRH_BRIDGE]: GRH makes Dokchitser parity unconditional.\n"
        "[MODE]: VERIFIED_REDUCTION\n"
        "[SUBGOALS]:\n```json\n"
        '[{"id":"A","title":"Order 0","lean_type":"∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], True"},'
        '{"id":"B","title":"Order 1","lean_type":"∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], True"}]\n'
        "```\n"
        "[LEAN4_PROOF]:\n```lean\nimport Statement\ntheorem red : True := trivial\n```\n"
    )
    # Regression test: core.response.extract() strips cleaned/content down to ONLY the json fence!
    ex = extract(sample, schema=None)
    assert "```lean" not in (ex.content or "")
    full = _extract_full_body(ex)
    assert _extract_mode(full) == "VERIFIED_REDUCTION"
    assert "modularity" in _extract_field(full, "IDEA")
    assert "Dokchitser" in _extract_field(full, "RH_GRH_BRIDGE")
    assert len(_extract_subgoals(full)) == 2
    assert "theorem red : True := trivial" in _extract_tagged_block(full, "lean")


def test_extract_lean_block_handles_fenceless_and_truncated_output() -> None:
    """REGRESYON: model `[LEAN4_PROOF]:` basligindan sonra ```lean isaretini
    atlayabiliyor. Eski ayristirici kapanis fence'i ZORUNLU tutuyordu ve bu
    turleri "NO_LEAN_BLOCK" sayiyordu (olcumde 22 bos turun tamami >=7500 token
    idi, yani kanit aslinda yazilmis ama atiliyordu)."""

    from reinmann.experiments.bsd_explorer import _extract_lean_block

    # 1) Baslik + FENCE'SIZ Lean govdesi
    raw = (
        "[IDEA]: Meromorfik mertebe dogrulanacak.\n"
        "[LEAN4_PROOF]:\n"
        "import Statement\n"
        "namespace BSD.Mero\n"
        "theorem meroOrder (E : WeierstrassCurve.Affine ℚ) : True := trivial\n"
        "end BSD.Mero\n"
    )
    got = _extract_lean_block(raw)
    assert "theorem meroOrder" in got
    assert "import Statement" in got
    # `end <ns>` satirinda kesilmeli, sonraki metin alinmamali
    assert "end BSD.Mero" in got
    assert got.rstrip().endswith("end BSD.Mero")

    # 2) Baslik + acik (kapanmamis) ```lean blogu -> tavan kirpilmasi toleransi
    raw_open = (
        "[LEAN4_PROOF]:\n```lean\n"
        "import Statement\n"
        "namespace BSD.Trunc\n"
        "theorem truncGoal : True := by\n"
        "  trivial\n"
    )
    got_open = _extract_lean_block(raw_open)
    assert "theorem truncGoal" in got_open

    # 3) Baslik olmadan, fence'siz `import Statement` ... `end <ns>` modulu
    raw_mod = (
        "Burada once bir seyler yaziliyor.\n"
        "import Statement\n"
        "namespace BSD.Direct\n"
        "theorem directGoal : True := trivial\n"
        "end BSD.Direct\n"
        "Metnin devami burada.\n"
    )
    got_mod = _extract_lean_block(raw_mod)
    assert "theorem directGoal" in got_mod
    assert "Metnin devami" not in got_mod

    # 4) KAPANMIS fence geriye donuk uyumlu kalmali
    raw_closed = (
        "[LEAN4_PROOF]:\n```lean\n"
        "import Statement\n"
        "theorem closedGoal : True := trivial\n"
        "```\n"
    )
    got_closed = _extract_lean_block(raw_closed)
    assert "theorem closedGoal" in got_closed
    assert "```" not in got_closed

    # 5) Lean icermeyen duz metin -> bos (uydurma blok yok)
    assert _extract_lean_block("Sadece duz metin, Lean yok.") == ""


def test_escape_hatch_feedback_points_to_offending_line() -> None:
    """REGRESYON: `sorry` redi konum vermedigi icin model ayni adimda tekrar
    `sorry` yaziyordu (olcum: Deney 8'de 4 turun 3'u, Deney 11'de 2 turun 2'si
    bu yuzde oldu). Red artik satiri ve o satirdaki kodu gostermeli."""

    code = (
        "import Statement\n"
        "namespace BSD.Verified.Attempt_X\n"
        "theorem t : True := by\n"
        "  have h : True := True\n"
        "  sorry\n"
        "end BSD.Verified.Attempt_X\n"
    )
    ok, code_rej, detail = BSDKernelSubmissionWall._static_escape_hatch_scan(code)
    assert ok is False
    assert code_rej == "GATE2_FORBIDDEN_ESCAPE_HATCH"
    assert "line 5" in detail
    assert "sorry" in detail
    # Geri besleme modele net yon veriyor
    assert "Replace ONLY that step" in detail

    # Temiz kod gecmeli
    ok2, _, _ = BSDKernelSubmissionWall._static_escape_hatch_scan(
        "import Statement\nnamespace BSD.Verified.Attempt_Y\ntheorem t : True := trivial\nend BSD.Verified.Attempt_Y\n"
    )
    assert ok2 is True


# ---------------------------------------------------------------------------
# 5. FastAPI Web Dashboard tests
# ---------------------------------------------------------------------------
def test_dashboard_api_end_to_end(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    app = create_bsd_dashboard_app(
        lean_dir=ldir,
        reports_dir=tmp_path / "bsd_dag",
        runner_dir=tmp_path / "bsd_runner",
        uploads_dir=tmp_path / "bsd_uploads",
    )
    client = TestClient(app)

    # HTML index loads
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "Birch &amp; Swinnerton-Dyer" in r_idx.text

    # State & DAG
    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    assert r_state.json()["dag_counts"]["total"] >= 5

    r_dag = client.get("/api/dag")
    assert r_dag.status_code == 200
    assert any(n["node_id"] == "SEED_HASSE_WEIL_RAT" for n in r_dag.json()["nodes"])

    # Pin & Hint
    assert client.post("/api/dag/SEED_HASSE_WEIL_RAT/pin", json={"pinned": True}).status_code == 200
    assert client.post("/api/dag/SEED_HASSE_WEIL_RAT/hint", json={"hint": "Try modularity theorem."}).status_code == 200
    nodes_by_id = {n["node_id"]: n for n in client.get("/api/dag").json()["nodes"]}
    assert nodes_by_id["SEED_HASSE_WEIL_RAT"]["pinned"] is True
    assert nodes_by_id["SEED_HASSE_WEIL_RAT"]["human_hint"] == "Try modularity theorem."

    # Upload file via base64 JSON API
    payload_b64 = base64.b64encode(b"New 2026 BSD Rank 2 preprint notes.").decode("ascii")
    r_up = client.post(
        "/api/upload",
        json={"filename": "preprint_2026.txt", "content_base64": payload_b64, "title": "Preprint 2026", "tags": ["bsd"]},
    )
    assert r_up.status_code == 200
    doc_id = r_up.json()["document"]["doc_id"]

    # Preview, toggle, delete
    r_det = client.get(f"/api/knowledge/{doc_id}")
    assert r_det.status_code == 200 and "BSD Rank 2 preprint" in r_det.json()["content"]
    assert client.post(f"/api/knowledge/{doc_id}/toggle", json={"enabled": False}).status_code == 200
    assert client.delete(f"/api/knowledge/{doc_id}").status_code == 200

    # Add note
    r_note = client.post("/api/notes", json={"title": "Selmer bound", "content": "Check 2-Selmer via GRH."})
    assert r_note.status_code == 200

    # Update config
    r_cfg = client.post(
        "/api/config",
        json={"model_slot": "mistral-large-4-1t-a52b", "repair_slot": "or-ernie-5.5-flash-free", "max_turns": 6, "wave_pause_s": 15},
    )
    assert r_cfg.status_code == 200
    assert r_cfg.json()["config"]["model_slot"] == "mistral-large-4-1t-a52b"

    # Bad upload extension returns 400
    r_bad = client.post("/api/upload", json={"filename": "bad.bin", "content_base64": payload_b64})
    assert r_bad.status_code == 400


# ---------------------------------------------------------------------------
# 6. Regression tests for review-discovered bugs (Step 2–4 fixes)
# ---------------------------------------------------------------------------
def test_dag_preserves_cross_process_pin_and_hint_edits(tmp_path: Path) -> None:
    dag_path = tmp_path / "goal_dag.json"
    runner_dag = BSDProofDAG(dag_path)
    ui_dag = BSDProofDAG(dag_path)

    ui_dag.pin_node("SEED_MORDELL_WEIL_RAT", True)
    ui_dag.set_human_hint("SEED_MORDELL_WEIL_RAT", "Use 2-descent + canonical height.")

    # Runner immediately sees UI pin without restart
    picked = runner_dag.acquire_open_nodes(1)
    assert picked[0].node_id == "SEED_MORDELL_WEIL_RAT"
    assert picked[0].human_hint == "Use 2-descent + canonical height."

    # Runner saving another node's failure MUST NOT clobber UI pin or hint
    runner_dag.note_failure("SEED_HASSE_WEIL_RAT", "LEAN_COMPILE_ERROR")
    fresh = BSDProofDAG(dag_path)
    n = fresh.get_node("SEED_MORDELL_WEIL_RAT")
    assert n is not None
    assert n.pinned is True
    assert n.human_hint == "Use 2-descent + canonical height."


@needs_rh_corpus
def test_knowledge_store_newest_first_and_full_alpoge_corpus(tmp_path: Path) -> None:
    import time as _t

    store = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    builtin_ids = {d["doc_id"] for d in store.list_documents(include_builtin=True) if d["source_kind"].startswith("BUILTIN")}
    for expected_id in ("RH_ALPOGE_REMARK", "RH_OUTLINE_TEX", "RH_ZETA_PAPER_V2", "RH_LEAN_INDEX", "RH_LEAN_CONTENTS"):
        assert expected_id in builtin_ids

    store.upload_file(filename="old1.md", raw_bytes=("OLD1 " + "A" * 3800).encode(), title="Old 1", priority="high")
    _t.sleep(1.05)
    store.upload_file(filename="old2.md", raw_bytes=("OLD2 " + "B" * 3800).encode(), title="Old 2", priority="high")
    _t.sleep(1.05)
    store.upload_file(filename="old3.md", raw_bytes=("OLD3 " + "C" * 3800).encode(), title="Old 3", priority="high")
    _t.sleep(1.05)
    store.upload_file(filename="newest.md", raw_bytes=b"NEWEST_2026_BREAKTHROUGH_MARKER", title="Newest", priority="high")

    ctx = store.build_agent_prompt_context(node_title="WeakBSD", max_user_chars=11000)
    assert "NEWEST_2026_BREAKTHROUGH_MARKER" in ctx


def test_wall_hardened_gate2_and_fallback_context_overflow(tmp_path: Path) -> None:
    from reinmann.llm.providers.fallback import FallbackModel

    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")

    for bad_code in (
        "import Statement\nset_option debug.skipKernelTC true\ntheorem t : True := trivial",
        "import Statement\n@[simp, implemented_by foo]\ndef x := 1\ntheorem t : True := trivial",
        "import Statement\nrun_cmd pure ()\ntheorem t : True := trivial",
        "import Statement\nunsafe def u : Nat := 0\ntheorem t : True := trivial",
        "import Statement\nnamespace BSD\ntheorem t : True := trivial\nend BSD",
        "import Statement\ntheorem __joint_vacuity : True := trivial",
    ):
        ok, code, _ = wall._static_escape_hatch_scan(bad_code)
        assert not ok, f"Should have rejected: {bad_code}"
        assert code in ("GATE2_FORBIDDEN_ESCAPE_HATCH", "GATE2_FORBIDDEN_NAMESPACE")

    class NarrowModel:
        model_id = "nvidia/nemotron-3-ultra-550b-a55b"
        family = "nemotron"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            return Extracted(ParseStatus.REFUSED, error="istem baglami asiyor: tahmini istem 18000 token"), Usage()

    class WideModel:
        model_id = "baidu/ernie-5.5-flash-preview:free"
        family = "ernie"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            return Extracted(ParseStatus.OK, raw="ok", cleaned="ok"), Usage(served_model=self.model_id)

    fb = FallbackModel(NarrowModel(), WideModel(), "nemotron-550b", "or-ernie-5.5-flash-free")
    ex, u = fb.generate(None)
    assert ex.status == ParseStatus.OK
    assert u.served_model == "baidu/ernie-5.5-flash-preview:free"


def test_explorer_mid_attempt_upload_lean_block_and_exception_recovery(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_explorer import _extract_lean_block

    multi_fence = (
        "[IDEA]: Recall `WeakBSD`:\n```lean\nmeromorphicOrderAt L 1 = 0\n```\n"
        "[MODE]: DIRECT_CLOSE\n"
        "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.M\ntheorem real_thm : True := trivial\nend BSD.Verified.M\n```\n"
    )
    extracted = _extract_lean_block(multi_fence)
    assert "real_thm" in extracted and "namespace BSD.Verified.M" in extracted

    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")

    repair_prompts: list[str] = []

    class FlakyPrimary:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            # Upload arrives mid-attempt right after Turn 1 fails!
            knowledge.add_note(title="MidWaveArrival", content="LIVE_MID_ATTEMPT_INSIGHT_999")
            raise RuntimeError("transient connection reset")

    class RepairFallback:
        model_id = "baidu/ernie-5.5-flash-preview:free"
        family = "ernie"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            repair_prompts.append(req.prompt)
            txt = (
                "[IDEA]: Using LIVE_MID_ATTEMPT_INSIGHT_999.\n"
                "[MODE]: DIRECT_CLOSE\n"
                "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.R\ntheorem ok_thm : True := trivial\nend BSD.Verified.R\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class OkWall:
        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=True,
                stage_reached="GATE_7_PROMOTED",
                promoted_module="BSD.Verified.V_Mid",
                chosen_theorem="BSD.Verified.R.ok_thm",
                claimed_target=kwargs["node_id"],
            )

    exp = BSDZeroEscapeExplorer(OkWall(), dag, journal, knowledge)  # type: ignore[arg-type]
    res = exp.run_node_attempt(
        FlakyPrimary(),
        attempt_id="MID_A1",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=3,
        repair_model=RepairFallback(),
    )
    assert res["accepted"] is True
    assert len(repair_prompts) == 1
    assert "LIVE_MID_ATTEMPT_INSIGHT_999" in repair_prompts[0]


def test_dashboard_html_no_broken_edit_hint_quotes() -> None:
    from reinmann.web.bsd_dashboard import _DASHBOARD_HTML

    assert 'onclick="editHint(\'${esc(n.node_id)}\')"' in _DASHBOARD_HTML
    assert "JSON.stringify(n.human_hint" not in _DASHBOARD_HTML
    assert "window._dagHints" in _DASHBOARD_HTML
    assert "DURDURULDU (son:" in _DASHBOARD_HTML
    assert "function updateLogPre(" in _DASHBOARD_HTML
    assert "prevTop" in _DASHBOARD_HTML


def test_runner_counter_recovery_and_wave_start_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "run_bsd_research.py"
    spec = importlib.util.spec_from_file_location("run_bsd_research_mod", script_path)
    assert spec is not None and spec.loader is not None
    runner_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner_mod)

    ldir = _make_fake_lean_dir(tmp_path)
    rdir = tmp_path / "bsd_dag"
    run_dir = tmp_path / "bsd_runner"
    rdir.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)

    # Stale runner_state.json behind verified Lean namespace BSD_W0003_A00003
    state_path = run_dir / "runner_state.json"
    state_path.write_text(json.dumps({"wave_idx": 2, "attempt_idx": 2, "verified_modules": 0}), encoding="utf-8")
    (rdir / "research_journal.jsonl").write_text(
        json.dumps({"attempt_id": "BSD_W0002_A00002"}) + "\n", encoding="utf-8"
    )
    (ldir / "BSD" / "Verified" / "V_KimiW3_OrderZero_1185.lean").write_text(
        "import Statement\nnamespace BSD.Verified.Attempt_BSD_W0003_A00003\n"
        "theorem t : True := trivial\nend BSD.Verified.Attempt_BSD_W0003_A00003\n",
        encoding="utf-8",
    )
    (ldir / "BSD" / "Verified" / "index.json").write_text(
        json.dumps({
            "modules": [{
                "stem": "V_KimiW3_OrderZero_1185",
                "module_name": "BSD.Verified.V_KimiW3_OrderZero_1185",
                "theorems": ["BSD.Verified.Attempt_BSD_W0003_A00003.t"],
            }],
            "signatures": {},
        }),
        encoding="utf-8",
    )

    w_idx, a_idx = runner_mod._recover_wave_attempt_counters(state_path, rdir, ldir)
    assert (w_idx, a_idx) == (3, 3)

    # Verify runner persists wave/attempt counters AT WAVE START (before LLM finishes)
    mid_wave_state: dict[str, Any] = {}

    class InspectingModel:
        model_id = "mock/inspector"
        family = "mock"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            nonlocal mid_wave_state
            mid_wave_state = json.loads(state_path.read_text(encoding="utf-8"))
            txt = (
                "[IDEA]: Quick check.\n"
                "[MODE]: DIRECT_CLOSE\n"
                "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.Attempt_BSD_W0004_A00004\n"
                "theorem ok : True := trivial\nend BSD.Verified.Attempt_BSD_W0004_A00004\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    monkeypatch.setattr(BSDKernelSubmissionWall, "ensure_initialized", lambda self: None)
    monkeypatch.setattr(
        BSDKernelSubmissionWall,
        "submit_dag_direct_close",
        lambda self, lean_code, **kw: WallSubmissionResult(
            accepted=False,
            stage_reached="GATE_3_LAKE_BUILD",
            rejection_code="LEAN_COMPILE_ERROR",
            rejection_detail="mock.lean:1:0: error: mock",
        ),
    )

    out = runner_mod.run_bsd_research_loop(
        max_waves=1,
        lean_dir=ldir,
        reports_dir=rdir,
        runner_dir=run_dir,
        uploads_dir=tmp_path / "uploads",
        model_override=InspectingModel(),
        max_turns_override=1,
    )
    assert out["waves_completed"] == 1
    assert mid_wave_state["status"] == "RUNNING"
    assert mid_wave_state["wave_idx"] == 4
    assert mid_wave_state["attempt_idx"] == 4
    assert mid_wave_state["current_attempt_id"] == "BSD_W0004_A00004"
    assert mid_wave_state["verified_modules"] == 1


def test_unique_namespace_avoids_verified_collision(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_explorer import _choose_unique_namespace

    ldir = _make_fake_lean_dir(tmp_path)
    (ldir / "BSD" / "Verified" / "V_First.lean").write_text(
        "import Statement\nnamespace BSD.Verified.Attempt_BSD_W0003_A00003\n"
        "theorem t1 : True := trivial\nend BSD.Verified.Attempt_BSD_W0003_A00003\n",
        encoding="utf-8",
    )
    (ldir / "BSD" / "Verified" / "V_Second.lean").write_text(
        "import Statement\nnamespace BSD.Verified.Attempt_BSD_W0003_A00003_2\n"
        "theorem t2 : True := trivial\nend BSD.Verified.Attempt_BSD_W0003_A00003_2\n",
        encoding="utf-8",
    )
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    existing = wall.existing_verified_namespaces()
    assert "BSD.Verified.Attempt_BSD_W0003_A00003" in existing
    assert "BSD.Verified.Attempt_BSD_W0003_A00003_2" in existing
    assert _choose_unique_namespace(wall, "BSD_W0003_A00003") == "BSD.Verified.Attempt_BSD_W0003_A00003_3"
    assert _choose_unique_namespace(wall, "BSD_W0004_A00004") == "BSD.Verified.Attempt_BSD_W0004_A00004"


def test_explorer_mid_attempt_human_hint_reload_and_progress_heartbeats(tmp_path: Path) -> None:
    dag_path = tmp_path / "goal_dag.json"
    dag = BSDProofDAG(dag_path)
    ui_dag = BSDProofDAG(dag_path)
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")

    seen_prompts: list[str] = []
    progress_events: list[str] = []

    class TwoTurnModel:
        model_id = "mock/two-turn"
        family = "mock"

        def __init__(self) -> None:
            self.n = 0

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            self.n += 1
            seen_prompts.append(req.prompt)
            if self.n == 1:
                # Cross-process UI adds a human hint while Turn 1 is running
                ui_dag.set_human_hint("SEED_HASSE_WEIL_RAT", "LIVE_HINT_MID_ATTEMPT_777")
                txt = (
                    "[IDEA]: First try.\n"
                    "[MODE]: DIRECT_CLOSE\n"
                    "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.Attempt_H1\n"
                    "theorem try1 : True := trivial\nend BSD.Verified.Attempt_H1\n```"
                )
            else:
                txt = (
                    "[IDEA]: Applied live hint.\n"
                    "[MODE]: DIRECT_CLOSE\n"
                    "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.Attempt_H1\n"
                    "theorem try2 : True := trivial\nend BSD.Verified.Attempt_H1\n```"
                )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class TwoTurnWall:
        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            if "try2" in lean_code:
                return WallSubmissionResult(
                    accepted=True,
                    stage_reached="GATE_7_PROMOTED",
                    promoted_module="BSD.Verified.V_H1",
                    chosen_theorem="BSD.Verified.Attempt_H1.try2",
                    claimed_target=kwargs["node_id"],
                )
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail="x.lean:1:0: error: try again",
            )

    exp = BSDZeroEscapeExplorer(TwoTurnWall(), dag, journal, knowledge)  # type: ignore[arg-type]
    res = exp.run_node_attempt(
        TwoTurnModel(),
        attempt_id="HINT_A1",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=3,
        on_progress=progress_events.append,
    )
    assert res["accepted"] is True
    assert len(seen_prompts) == 2
    assert "LIVE_HINT_MID_ATTEMPT_777" not in seen_prompts[0]
    assert "LIVE_HINT_MID_ATTEMPT_777" in seen_prompts[1]
    assert "UPDATED LIVE DURING THIS ATTEMPT" in seen_prompts[1]
    assert any("VERIFYING_IN_LEAN" in ev for ev in progress_events)
    assert any("VERIFIED (REJECTED:LEAN_COMPILE_ERROR)" in ev for ev in progress_events)
    assert any("VERIFIED (ACCEPTED)" in ev for ev in progress_events)


def test_dashboard_polling_avoids_double_journal_read_and_wall_rehash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall_inits = 0
    journal_reads = 0

    orig_wall_init = BSDKernelSubmissionWall.__init__
    orig_load_attempts = BSDResearchJournal.load_attempts

    def counted_wall_init(self: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal wall_inits
        wall_inits += 1
        orig_wall_init(self, *args, **kwargs)

    def counted_load_attempts(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal journal_reads
        journal_reads += 1
        return orig_load_attempts(self, *args, **kwargs)

    monkeypatch.setattr(BSDKernelSubmissionWall, "__init__", counted_wall_init)
    monkeypatch.setattr(BSDResearchJournal, "load_attempts", counted_load_attempts)

    app = create_bsd_dashboard_app(
        lean_dir=ldir,
        reports_dir=tmp_path / "bsd_dag",
        runner_dir=tmp_path / "bsd_runner",
        uploads_dir=tmp_path / "bsd_uploads",
    )
    client = TestClient(app)
    for _ in range(3):
        r = client.get("/api/state")
        assert r.status_code == 200

    assert wall_inits == 1, f"Expected single BSDKernelSubmissionWall init, got {wall_inits}"
    assert journal_reads == 3, f"Expected 1 journal read per /api/state poll (3 total), got {journal_reads}"


def test_lean433_tagged_error_formatting_and_counting() -> None:
    from reinmann.experiments.bsd_explorer import _count_lean_errors, _format_focused_lean_error
    from reinmann.experiments.bsd_proof_dag import _count_lean_errors as dag_count_errors

    lean_src = "\n".join([f"line {i}" for i in range(1, 20)])
    diag = (
        "C:\\proj\\C_test.lean:5:0: warning: no module docstring\n"
        "C:\\proj\\C_test.lean:10:4: error(lean.unknownIdentifier): Unknown constant `Foo`\n"
        "C:\\proj\\C_test.lean:14:2: error: type mismatch\n"
    )
    assert _count_lean_errors(diag) == 2
    assert dag_count_errors(diag) == 2
    focused = _format_focused_lean_error(lean_src, diag)
    assert "--- Error context around line 10 ---" in focused
    assert "--- Error context around line 14 ---" in focused


def test_extract_lean_compiler_errors_preserves_lean433_tagged_errors() -> None:
    from reinmann.gate.formal_verification_gate import extract_lean_compiler_errors

    raw_diag = (
        "C:\\proj\\C_test.lean:5:0: warning: This file has no module docstring\n"
        "C:\\proj\\C_test.lean:14:4: error(lean.unknownIdentifier): Unknown constant `Module.rank_eq_zero_iff.mpr`\n"
        "C:\\proj\\C_test.lean:20:0: warning(linter.unusedVariables): unused variable `x`\n"
    )
    out = extract_lean_compiler_errors(raw_diag)
    assert "error(lean.unknownIdentifier): Unknown constant `Module.rank_eq_zero_iff.mpr`" in out
    assert "module docstring" not in out
    assert "unusedVariables" not in out

    # When only warnings exist (no errors), warnings are preserved
    warn_only = extract_lean_compiler_errors("C:\\proj\\C_test.lean:20:0: warning(linter.unusedVariables): unused variable `x`")
    assert "warning(linter.unusedVariables)" in warn_only


def test_focused_lean_error_aligns_lines_after_import_bsd_expansion(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    # Add two verified modules so `import BSD` expands by +2 lines
    for stem in ("V_One", "V_Two"):
        (ldir / "BSD" / "Verified" / f"{stem}.lean").write_text(
            f"import Statement\nnamespace BSD.Verified.{stem}\ntheorem ok : True := trivial\nend BSD.Verified.{stem}\n",
            encoding="utf-8",
        )
    (ldir / "BSD" / "Verified" / "index.json").write_text(
        json.dumps({
            "modules": [
                {"stem": "V_One", "module_name": "BSD.Verified.V_One", "theorems": ["BSD.Verified.V_One.ok"]},
                {"stem": "V_Two", "module_name": "BSD.Verified.V_Two", "theorems": ["BSD.Verified.V_Two.ok"]},
            ],
            "signatures": {},
        }),
        encoding="utf-8",
    )
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")

    raw_lean = (
        "import Statement\n"
        "import BSD\n\n"
        "namespace BSD.Verified.Attempt_Shift\n\n"
        "theorem bad : True := by\n"
        "  exact MissingConst\n\n"
        "end BSD.Verified.Attempt_Shift"
    )
    expanded = wall._expand_bsd_imports(raw_lean)
    expanded_lines = expanded.splitlines()
    target_ln = next(i for i, ln in enumerate(expanded_lines, 1) if "MissingConst" in ln)
    assert target_ln > 7  # Shifted beyond raw_lean line 7

    prompts: list[str] = []

    class ShiftModel:
        model_id = "mock/shift"
        family = "mock"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            prompts.append(req.prompt)
            txt = f"[IDEA]: Test line alignment.\n[MODE]: DIRECT_CLOSE\n[LEAN4_PROOF]:\n```lean\n{raw_lean}\n```"
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    wall.submit_dag_direct_close = lambda lean_code, **kw: WallSubmissionResult(  # type: ignore[method-assign]
        accepted=False,
        stage_reached="GATE_3_LAKE_BUILD",
        rejection_code="LEAN_COMPILE_ERROR",
        rejection_detail=f"C_test.lean:{target_ln}:8: error(lean.unknownIdentifier): Unknown constant `MissingConst`",
    )

    exp = BSDZeroEscapeExplorer(wall, dag, journal, knowledge)
    exp.run_node_attempt(ShiftModel(), attempt_id="SHIFT_A1", node_id="SEED_HASSE_WEIL_RAT", max_turns=2)
    assert len(prompts) == 2
    assert f"--- Error context around line {target_ln} ---" in prompts[1]
    assert f"{target_ln:4d} > |   exact MissingConst" in prompts[1]


def test_explorer_escalates_back_to_primary_after_two_repair_failures(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")

    call_order: list[str] = []

    class PrimaryModel:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            call_order.append("primary")
            txt = (
                "[IDEA]: Primary attempt.\n[MODE]: DIRECT_CLOSE\n"
                "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.Esc\n"
                f"theorem p_{len(call_order)} : True := trivial\nend BSD.Verified.Esc\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class RepairModel:
        model_id = "baidu/ernie-5.5-flash-preview:free"
        family = "ernie"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            call_order.append("repair")
            txt = (
                "[IDEA]: Repair attempt.\n[MODE]: DIRECT_CLOSE\n"
                "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.Esc\n"
                f"theorem r_{len(call_order)} : True := trivial\nend BSD.Verified.Esc\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class FailingWall:
        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kw: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail="x.lean:1:0: error(lean.unknownIdentifier): nope",
            )

    exp = BSDZeroEscapeExplorer(FailingWall(), dag, journal, knowledge)  # type: ignore[arg-type]
    exp.run_node_attempt(
        PrimaryModel(),
        attempt_id="ESC_A1",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=5,
        repair_model=RepairModel(),
    )
    # Turn 1 primary -> Turn 2 repair -> Turn 3 repair -> Turn 4 ESCALATES back to primary -> Turn 5 repair
    assert call_order == ["primary", "repair", "repair", "primary", "repair"]


def test_wall_rejects_comment_or_directive_injection_in_subgoal_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    monkeypatch.setattr(wall, "ensure_initialized", lambda: None)

    for bad_sub in (
        "∀ (E : WeierstrassCurve.Affine ℚ), True -- ) comment injection",
        "∀ (E : WeierstrassCurve.Affine ℚ), /- block -/ True",
        "∀ (E : WeierstrassCurve.Affine ℚ), True\n#print axioms True",
    ):
        res = wall.submit_dag_verified_reduction(
            "import Statement\ntheorem t : True := trivial",
            node_id="N1",
            node_type_expr="_root_.Statement.WeakBSDAll",
            subgoals=[
                {"id": "S1", "title": "bad", "lean_type": bad_sub},
                {"id": "S2", "title": "ok", "lean_type": "∀ (E : WeierstrassCurve.Affine ℚ), E.Point = E.Point"},
            ],
        )
        assert not res.accepted and res.rejection_code == "GATE2_FORBIDDEN_SUBGOAL_INJECTION"


def test_runner_survives_transient_wave_exception_and_halts_on_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "run_bsd_research.py"
    spec = importlib.util.spec_from_file_location("run_bsd_research_resilience", script_path)
    assert spec is not None and spec.loader is not None
    runner_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner_mod)

    ldir = _make_fake_lean_dir(tmp_path)
    rdir = tmp_path / "bsd_dag"
    run_dir = tmp_path / "bsd_runner"
    monkeypatch.setattr(BSDKernelSubmissionWall, "ensure_initialized", lambda self: None)

    calls = 0

    def flaky_run_attempt(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("transient OneDrive file lock")
        return {
            "accepted": False,
            "stage_reached": "GATE_3_LAKE_BUILD",
            "rejection_code": "LEAN_COMPILE_ERROR",
            "served_model": "mock/ok",
            "duration_s": 0.1,
            "total_tokens": 10,
        }

    monkeypatch.setattr(BSDZeroEscapeExplorer, "run_node_attempt", flaky_run_attempt)
    out = runner_mod.run_bsd_research_loop(
        max_waves=2,
        lean_dir=ldir,
        reports_dir=rdir,
        runner_dir=run_dir,
        uploads_dir=tmp_path / "uploads",
        model_override=SimpleNamespace(model_id="mock/ok", family="mock"),
        max_turns_override=1,
    )
    assert calls == 2
    assert out["waves_completed"] == 2

    # Gate 1 StatementTamperError must still halt fail-closed (never swallowed!)
    def tamper_attempt(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise StatementTamperError("GATE1_STATEMENT_TAMPERED")

    monkeypatch.setattr(BSDZeroEscapeExplorer, "run_node_attempt", tamper_attempt)
    with pytest.raises(StatementTamperError):
        runner_mod.run_bsd_research_loop(
            max_waves=1,
            lean_dir=ldir,
            reports_dir=rdir,
            runner_dir=run_dir,
            uploads_dir=tmp_path / "uploads",
            model_override=SimpleNamespace(model_id="mock/ok", family="mock"),
            max_turns_override=1,
        )


def test_dashboard_stop_updates_runner_state_and_html_has_noop_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from reinmann.web import bsd_dashboard as dash_mod

    assert "function setHtmlIfChanged(" in dash_mod._DASHBOARD_HTML
    assert "window._lastHtmlCache" in dash_mod._DASHBOARD_HTML

    mgr = dash_mod.RunnerManager(tmp_path, tmp_path / "dag", tmp_path / "runner")
    mgr.pid_path.write_text("999999", encoding="utf-8")
    mgr.state_path.write_text(json.dumps({"status": "RUNNING", "wave_idx": 5}), encoding="utf-8")
    monkeypatch.setattr(dash_mod, "_pid_alive", lambda pid: pid == 999999)
    killed: list[int] = []
    monkeypatch.setattr(dash_mod, "_kill_pid_tree", lambda pid: killed.append(pid))

    res = mgr.stop()
    assert res["stopped"] is True
    assert killed == [999999]
    st = json.loads(mgr.state_path.read_text(encoding="utf-8"))
    assert st["status"] == "STOPPED"


def test_nvidia_nim_and_openrouter_use_httpx_read_timeout_and_close_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx
    from reinmann.llm.base import Request
    from reinmann.llm.providers.nvidia_nim import NvidiaNimModel
    from reinmann.llm.providers.openrouter import OpenRouterModel

    nim = NvidiaNimModel(model_id="moonshotai/kimi-k3.1-pro", api_key="k", timeout=900)
    nim_client = nim._get_client()
    assert isinstance(nim_client.timeout, httpx.Timeout)
    assert nim_client.timeout.read == 300.0
    assert nim_client.timeout.connect == 30.0

    nim_fast = NvidiaNimModel(model_id="stepfun-ai/step-5-preview", api_key="k", timeout=90)
    assert nim_fast._get_client().timeout.read == 90.0

    or_mod = OpenRouterModel(model_id="baidu/ernie-5.5-flash-preview:free", api_key="k", timeout=180)
    or_client = or_mod._get_client()
    assert isinstance(or_client.timeout, httpx.Timeout)
    assert or_client.timeout.read == 180.0

    # Verify _create ALWAYS closes stream in finally even without cancel_event
    closed = {"flag": False}

    class FakeStream:
        def __iter__(self):
            return iter([])

        def close(self) -> None:
            closed["flag"] = True

    class FakeChat:
        class completions:
            @staticmethod
            def create(**_kw: Any) -> FakeStream:
                return FakeStream()

    class FakeClient:
        chat = FakeChat()

    nim._create(FakeClient(), {"model": "m", "messages": []})
    assert closed["flag"] is True


def test_dashboard_runner_manager_watchdog_restarts_stale_and_exited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from reinmann.web import bsd_dashboard as dash_mod

    mgr = dash_mod.RunnerManager(
        tmp_path,
        tmp_path / "dag",
        tmp_path / "runner",
        stale_timeout_s=10,
        enable_watchdog=False,
    )
    mgr._desired_24x7 = True
    mgr._started_at = 100.0
    mgr.pid_path.write_text("424242", encoding="utf-8")
    mgr.heartbeat_path.write_text("old heartbeat", encoding="utf-8")
    os.utime(mgr.heartbeat_path, (100.0, 100.0))

    killed: list[int] = []
    restarted: list[int] = []
    monkeypatch.setattr(dash_mod, "_pid_alive", lambda pid: pid == 424242)
    monkeypatch.setattr(dash_mod, "_kill_pid_tree", lambda pid: killed.append(pid))
    monkeypatch.setattr(mgr, "start", lambda max_waves=0: restarted.append(max_waves) or {"started": True})

    out = mgr.check_watchdog_once(now=150.0)
    assert out["action"] == "restarted_stale"
    assert killed == [424242]
    assert restarted == [0]
    assert mgr._stale_restarts == 1
    assert "Stale heartbeat" in mgr.log_path.read_text(encoding="utf-8")

    # Breakthrough state stops watchdog cleanly
    mgr.state_path.write_text(json.dumps({"status": "BREAKTHROUGH"}), encoding="utf-8")
    out2 = mgr.check_watchdog_once(now=200.0)
    assert out2["action"] == "breakthrough_halt"
    assert mgr._desired_24x7 is False


def test_wall_blocks_rank_zero_equivalence_ping_pong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    monkeypatch.setattr(wall, "ensure_initialized", lambda: None)

    ord0_finite = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), "
        "HasseWeil.HasMeromorphicContinuation E L → meromorphicOrderAt L 1 = 0 → Finite E.Point"
    )
    nonvan_finrank = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), "
        "HasseWeil.HasMeromorphicContinuation E L → L 1 ≠ 0 → Module.finrank ℤ E.Point = 0"
    )
    anc_ord0_finrank = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), "
        "HasseWeil.HasMeromorphicContinuation E L → meromorphicOrderAt L 1 = 0 → Module.finrank ℤ E.Point = 0"
    )

    res = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="PINGPONG_TEST",
        node_type_expr=ord0_finite,
        ancestor_types=[anc_ord0_finrank],
        subgoals=[
            {"id": "S1", "title": "ping-pong back to finrank", "lean_type": nonvan_finrank},
            {"id": "S2", "title": "helper", "lean_type": "∀ (M : Type) [AddCommGroup M], Finite M → Module.finrank ℤ M = 0"},
        ],
    )
    assert not res.accepted
    assert res.stage_reached == "GATE_4_5_ANTI_VACUITY"
    assert res.rejection_code == "REDUCTION_EQUIVALENCE_PING_PONG"


def test_dag_deduplicates_identical_subgoals_and_schedules_shallow_fronts_first(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    mw_type = dag.nodes["SEED_MORDELL_WEIL_RAT"].lean_type
    extra_type = "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], ∃ (h : E.Point → ℝ), True"

    created = dag.mark_reduced(
        "SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO" if "SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO" in dag.nodes else "SEED_HASSE_WEIL_RAT",
        reduction_theorem="BSD.Verified.Fake.red",
        reduction_module="BSD.Verified.Fake",
        subgoals=[
            {"id": "MW", "title": "Mordell Weil", "lean_type": mw_type},
            {"id": "NEW", "title": "New leaf", "lean_type": extra_type},
        ],
    )
    # SEED_MORDELL_WEIL_RAT already exists, so only the genuinely new subgoal is created
    assert len(created) == 1
    parent = dag.nodes["SEED_HASSE_WEIL_RAT"]
    assert "SEED_MORDELL_WEIL_RAT" in parent.child_ids

    # Shallow untouched nodes (depth=1) must be scheduled before deeper leaves (depth=2)
    chosen = dag.acquire_open_nodes(count=1)
    assert chosen[0].depth == 1


def test_experiential_model_free_guard_streaming_and_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from reinmann.llm.base import Request
    from reinmann.llm.providers.experiential import ExperientialModel
    from reinmann.llm.providers.fallback import FallbackModel
    from reinmann.llm.registry import Registry

    # Paid models without :free are blocked by default
    with pytest.raises(ValueError):
        ExperientialModel(model_id="ergo-1.0", api_key="k")

    m = ExperientialModel(model_id="ergo-1.0:free", api_key="k")

    class FakeModelsResp:
        data = [SimpleNamespace(id="ergo-1.0"), SimpleNamespace(id="other")]

    class FakeDelta:
        content = "theorem ok : True := trivial"
        reasoning_content = None
        reasoning = None

    class FakeChoice:
        delta = FakeDelta()
        finish_reason = "stop"

    class FakeChunk:
        choices = [FakeChoice()]
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        model = "ergo-1.0"

    class FakeStream:
        closed = False

        def __iter__(self):
            return iter([FakeChunk()])

        def close(self) -> None:
            self.closed = True

    fake_stream = FakeStream()

    class FakeClient:
        class models:
            @staticmethod
            def list() -> FakeModelsResp:
                return FakeModelsResp()

        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> FakeStream:
                    return fake_stream

    monkeypatch.setattr(m, "_get_client", lambda: FakeClient())
    h = m.health()
    assert h["ok"] is True

    ex, usage = m.generate(Request(prompt="hello", num_predict=256))
    assert fake_stream.closed is True
    assert "theorem ok" in ex.raw
    assert usage.served_model == "experiential/ergo-1.0"

    # When 48h promo expires (insufficient_credits), FallbackModel switches immediately
    class QuotaExpiredClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> Any:
                    raise RuntimeError("429 insufficient_credits: Your organization has no available platform credits")

    monkeypatch.setattr(m, "_get_client", lambda: QuotaExpiredClient())

    class BackupModel:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: Request) -> tuple[Extracted, Usage]:
            return Extracted(ParseStatus.OK, raw="fallback ok", cleaned="fallback ok"), Usage(served_model=self.model_id)

    fb = FallbackModel(m, BackupModel(), "explabs-ergo-1.0-free", "kimi-k3.1-pro")
    ex_fb, u_fb = fb.generate(Request(prompt="hello", num_predict=256))
    assert u_fb.served_model == "moonshotai/kimi-k3.1-pro"
    assert "FALLBACK" in " ".join(ex_fb.notes)

    # Auto-grow on empty length (hidden reasoning consumed initial max_tokens)
    class EmptyLengthStream:
        def __iter__(self):
            c = FakeChunk()
            c.choices = [SimpleNamespace(delta=SimpleNamespace(content="", reasoning_content=None, reasoning=None), finish_reason="length")]
            return iter([c])

        def close(self) -> None:
            pass

    seen_budgets: list[int] = []

    class GrowClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kw: Any) -> Any:
                    seen_budgets.append(int(kw["max_tokens"]))
                    if len(seen_budgets) == 1:
                        return EmptyLengthStream()
                    return FakeStream()

    monkeypatch.setattr(m, "_get_client", lambda: GrowClient())
    ex_g, _u_g = m.generate(Request(prompt="hello", num_predict=16384))
    assert seen_budgets == [16384, 32768]
    assert "theorem ok" in ex_g.raw

    reg = Registry()
    mat = reg.model("R:MATHEMATICIAN")
    eng = reg.model("R:PROOF_ENGINEER")
    ref = reg.model("R:SKEPTIC")
    assert mat is not None
    assert mat.model_id == "moonshotai/kimi-k3.1-pro"
    assert eng is not None
    assert eng.model_id == "deepseek-v4.1-flash:free"
    assert ref is not None
    assert ref.model_id == "stepfun-ai/step-5-preview"
    assert eng.model_id != mat.model_id and ref.model_id != mat.model_id and ref.model_id != eng.model_id
    assert reg._create_from_slot("explabs-gpt-6-luna-free") is not None
    assert reg._create_from_slot("explabs-ergo-1.0-free") is not None
    assert reg._create_from_slot("or-flint-v1-free") is not None


def test_gate2_blocks_tactic_searches_and_sorry_stubs(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    for bad_code in [
        "import Statement\ntheorem t : True := by exact?",
        "import Statement\ntheorem t : True := by\n  apply?",
        "import Statement\ntheorem t : True := HasseWeil.exists_hasAnalyticContinuation_rat",
        "import Statement\ntheorem t : True := EllipticCurveRank.mordell_weil",
    ]:
        ok, code, _msg = wall._static_escape_hatch_scan(bad_code)
        assert not ok and code == "GATE2_FORBIDDEN_ESCAPE_HATCH", (bad_code, ok, code)


def test_dag_scheduler_prioritizes_closable_algebra_and_drains_deep_leaves_at_cap(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_proof_dag import MAX_OPEN_DYNAMIC_LEAVES, BsdNode

    assert MAX_OPEN_DYNAMIC_LEAVES >= 32
    dag = BSDProofDAG(tmp_path / "dag_sched.json")

    # Add a closable algebraic leaf (depth 4) and saturate dynamic open leaves past cap
    # NOTE: parents must be real nodes of the seed DAG — a dangling parent_id means the node has
    # no reduction link from a Weak root, so the Weak-scope selector reports it as unknown-linkage.
    dag.nodes["DYN_ALGEBRA_LEAF"] = BsdNode(
        node_id="DYN_ALGEBRA_LEAF",
        title="Closable group homomorphism leaf",
        lean_type="∀ (M : Type) [AddCommGroup M], True",
        status="OPEN",
        depth=4,
        parent_id="SEED_WEAK_BSD_GIVEN_CONT",
    )
    for i in range(MAX_OPEN_DYNAMIC_LEAVES):
        nid = f"DYN_FILLER_{i}"
        dag.nodes[nid] = BsdNode(
            node_id=nid,
            title=f"Filler {i}",
            lean_type=f"∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], E = E ∧ {i} = {i}",
            status="OPEN",
            depth=2,
            parent_id="SEED_WEAK_BSD_GIVEN_CONT",
        )
    dag.save()

    picked = dag.acquire_open_nodes(1)
    assert picked and picked[0].node_id == "DYN_ALGEBRA_LEAF"

    # When no algebraic leaf exists and leaf cap is reached, deepest open nodes drain first
    del dag.nodes["DYN_ALGEBRA_LEAF"]
    dag.nodes["DYN_DEEP_LEAF"] = BsdNode(
        node_id="DYN_DEEP_LEAF",
        title="Deep leaf",
        lean_type="∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], True",
        status="OPEN",
        depth=6,
        parent_id="ROOT_WEAK_BSD_DIRECT",
    )
    dag.save()
    picked2 = dag.acquire_open_nodes(1)
    assert picked2 and picked2[0].node_id == "DYN_DEEP_LEAF"


def test_idea_lab_synthesis_python_skeptic_and_explorer_feedback_loop(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab

    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    dag = BSDProofDAG(tmp_path / "rep" / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path / "rep")
    store = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    lab = BSDIdeaLab(tmp_path / "rep" / "idea_lab.json")

    seen_prompts: list[str] = []

    class SynthAndLeanModel:
        model_id = "fake-synth-model"
        family = "test"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            seen_prompts.append(req.prompt)
            sys_txt = getattr(req, "system", "") or ""
            if "R:HYPOTHESIS_SYNTHESIZER" in sys_txt:
                payload = json.dumps([
                    {
                        "title": "Valid Chebotarev-Selmer Bridge",
                        "source_a": "Alpoge GRH effective Chebotarev bound",
                        "source_b": "2-Selmer parity bound on E",
                        "bridge_mechanism": "Match Chebotarev auxiliary primes to annihilate local Tamagawa obstructions",
                        "proposed_lemma_sketch": "Subgoal splitting local-global Frobenius traces",
                        "python_test": "assert 2 + 2 == 4\nprint('PASS_BRIDGE')",
                    },
                    {
                        "title": "Broken Meromorphic Extension",
                        "source_a": "Bare Meromorphic L",
                        "source_b": "Pointwise value L 1 != 0",
                        "bridge_mechanism": "Assumes punctured meromorphic order implies pointwise value",
                        "proposed_lemma_sketch": "Meromorphic L -> meromorphicOrderAt L 1 = 0 -> L 1 != 0",
                        "python_test": "assert 1 == 2, 'COUNTEREXAMPLE: Function.update at s=1'",
                    },
                ])
                raw = f"```json\n{payload}\n```"
                return Extracted(ParseStatus.OK, raw=raw, cleaned=raw), Usage(served_model="fake-synth")

            if "R:SKEPTIC" in sys_txt:
                raw = json.dumps({"verdict": "PROMISING", "critique": "Non-circular split; local-global bridge is well-posed."})
                return Extracted(ParseStatus.OK, raw=raw, cleaned=raw), Usage(served_model="fake-skeptic")

            # Lean formalizer turn receives injected Idea Lab context!
            assert "IDEA & CROSS-BRIDGE SYNTHESIS LAB" in req.prompt
            assert "Valid Chebotarev-Selmer Bridge" in req.prompt
            assert "REFUTED IDEA PITFALLS TO AVOID" in req.prompt
            assert "Broken Meromorphic Extension" in req.prompt
            lean_reply = (
                "[IDEA]: Using [Valid Chebotarev-Selmer Bridge] to close node.\n"
                "[RH_GRH_BRIDGE]: Effective Chebotarev prime density.\n"
                "[USER_DOCS_USED]: NONE\n"
                "[MODE]: DIRECT_CLOSE\n"
                "[LEAN4_PROOF]:\n```lean\n"
                "import Statement\nimport BSD\n"
                "namespace BSD.Verified.Attempt_BSD_TEST_IDEA\n"
                "theorem ok_bridge : True := trivial\n"
                "end BSD.Verified.Attempt_BSD_TEST_IDEA\n```"
            )
            return Extracted(ParseStatus.OK, raw=lean_reply, cleaned=lean_reply), Usage(served_model="fake-lean")

    class AcceptWall:
        def build_context_summary(self) -> str:
            return "Verified summary"

        def get_referenced_verified_definitions(self, *_args: Any, **_kwargs: Any) -> str:
            return ""

        def submit_dag_direct_close(self, _lean: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=True,
                stage_reached="GATE_7_PROMOTED",
                promoted_module="BSD.Verified.V_Idea_Test",
                chosen_theorem="BSD.Verified.Attempt_BSD_TEST_IDEA.ok_bridge",
                claimed_target=kwargs["node_id"],
            )

    explorer = BSDZeroEscapeExplorer(
        AcceptWall(),  # type: ignore[arg-type]
        dag,
        journal,
        store,
        idea_lab=lab,
        enable_idea_synthesis=True,
    )
    entry = explorer.run_node_attempt(
        SynthAndLeanModel(),
        attempt_id="BSD_IDEA_TEST_1",
        node_id="SEED_WEAK_BSD_GIVEN_CONT",
        max_turns=2,
        repair_model=SynthAndLeanModel(),
    )
    assert entry["accepted"] is True
    assert len(entry["active_idea_ids"]) == 1

    lab.reload()
    counts = lab.counts()
    assert counts["total"] == 2
    assert counts["refuted"] == 1
    assert counts["proved"] == 1
    assert counts["tested"] >= 1
    proved = [i for i in lab.list_ideas() if i["status"] == "PROVED"]
    assert len(proved) == 1
    assert proved[0]["attempt_history"][0]["attempt_id"] == "BSD_IDEA_TEST_1"


def test_dashboard_idea_lab_api_and_html(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    app = create_bsd_dashboard_app(
        lean_dir=ldir,
        reports_dir=tmp_path / "rep",
        runner_dir=tmp_path / "run",
        uploads_dir=tmp_path / "up",
    )
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "view-ideas" in r_html.text
    assert "refreshIdeas" in r_html.text

    r_st = client.get("/api/state")
    assert r_st.status_code == 200
    assert "idea_lab_counts" in r_st.json()

    # Add human cross-bridge idea with passing Python scratchpad
    r_add = client.post(
        "/api/ideas",
        json={
            "node_id": "SEED_WEAK_BSD_GIVEN_CONT",
            "title": "Human Chebotarev + Rank Bound",
            "source_a": "Alpoge GRH Lemma",
            "source_b": "Selmer rank bound",
            "bridge_mechanism": "Couple effective primes with Selmer parity",
            "proposed_lemma_sketch": "Auxiliary prime splitting lemma",
            "python_code": "assert 3 * 3 == 9\nprint('HUMAN_PY_OK')",
            "pinned": False,
        },
    )
    assert r_add.status_code == 200
    idea_id = r_add.json()["idea"]["idea_id"]
    assert r_add.json()["idea"]["python_passed"] is True

    # Pinning the idea also pins the open DAG node
    r_pin = client.post(f"/api/ideas/{idea_id}/pin", json={"pinned": True})
    assert r_pin.status_code == 200
    assert r_pin.json()["idea"]["status"] == "PINNED"
    dag_nodes = {n["node_id"]: n for n in client.get("/api/dag").json()["nodes"]}
    assert dag_nodes["SEED_WEAK_BSD_GIVEN_CONT"]["pinned"] is True

    # Refuting & deleting works cleanly
    r_ref = client.post(f"/api/ideas/{idea_id}/refute", json={"reason": "Test refute"})
    assert r_ref.status_code == 200
    assert r_ref.json()["idea"]["status"] == "REFUTED"

    r_del = client.delete(f"/api/ideas/{idea_id}")
    assert r_del.status_code == 200
    assert len(client.get("/api/ideas").json()["ideas"]) == 0

    # Cross-process write to idea_lab.json must appear immediately in /api/state
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab

    ext_lab = BSDIdeaLab(tmp_path / "rep" / "idea_lab.json")
    ext_lab.add_idea(
        node_id="SEED_WEAK_BSD_GIVEN_CONT",
        title="External Runner Cross-Process Idea",
        source_a="Ext A",
        source_b="Ext B",
        bridge_mechanism="External mechanism",
        run_python=False,
    )
    r_st2 = client.get("/api/state")
    assert r_st2.status_code == 200
    assert r_st2.json()["idea_lab_counts"]["total"] == 1


def test_wall_ensure_initialized_rebuilds_missing_verified_olean(tmp_path: Path, monkeypatch: Any) -> None:
    import reinmann.experiments.bsd_kernel_engine as bke

    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    v_lean = ldir / "BSD" / "Verified" / "V_Dummy_123.lean"
    v_lean.write_text("import Statement\ntheorem dummy_ok : True := trivial\n", encoding="utf-8")
    (tmp_path / "rep" / "kernel").mkdir(parents=True, exist_ok=True)
    wall.index_path.write_text(
        json.dumps({"modules": [{"stem": "V_Dummy_123", "module_name": "BSD.Verified.V_Dummy_123"}], "signatures": {}}),
        encoding="utf-8",
    )
    wall._write_root_import_file()

    # Create pre-existing Statement/Core/BSD oleans, intentionally omitting BSD/Verified/V_Dummy_123.olean
    lib_root = ldir / ".lake" / "build" / "lib" / "lean"
    (lib_root / "BSD").mkdir(parents=True, exist_ok=True)
    for rel in ("Statement.olean", "BSD.olean", "BSD/Core.olean"):
        (lib_root / rel).write_bytes(b"ok")

    rebuilt: list[str] = []

    def fake_lean(_lean_dir: Path, target_file: Path, _timeout: int, olean_out: Path | None = None) -> tuple[bool, int, str]:
        rebuilt.append(target_file.name)
        if olean_out is not None:
            olean_out.parent.mkdir(parents=True, exist_ok=True)
            olean_out.write_bytes(b"rebuilt")
        return True, 0, ""

    monkeypatch.setattr(bke, "_run_lake_env_lean", fake_lean)
    wall.ensure_initialized()
    assert "V_Dummy_123.lean" in rebuilt
    assert (lib_root / "BSD" / "Verified" / "V_Dummy_123.olean").exists()

    # Verify daily-free-limit 429 fails fast without retrying and AddCommGroup A counts as algebraic
    from reinmann.experiments.bsd_proof_dag import BsdNode
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.experiential import ExperientialModel

    dag_alg = BSDProofDAG(tmp_path / "dag_alg.json")
    dag_alg.nodes["DYN_ALG_A"] = BsdNode(
        node_id="DYN_ALG_A",
        title="Group A leaf",
        lean_type="∀ (A : Type) [AddCommGroup A], True",
        status="OPEN",
        depth=5,
        parent_id="SEED_WEAK_BSD_GIVEN_CONT",
    )
    dag_alg.save()
    assert dag_alg.acquire_open_nodes(1)[0].node_id == "DYN_ALG_A"

    calls = {"n": 0}

    class DailyLimitClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> Any:
                    calls["n"] += 1
                    raise RuntimeError("Error code: 429 - You've reached the daily free limit for ergo-1.0:free.")

    em = ExperientialModel(api_key="test-key")
    monkeypatch.setattr(em, "_get_client", lambda: DailyLimitClient())
    ex_lim, _u_lim = em.generate(LlmReq(prompt="hi", num_predict=128))
    assert ex_lim.status == ParseStatus.REFUSED
    assert calls["n"] == 1
    # Cooldown prevents wasted HTTP call on immediate subsequent invocation
    ex_lim2, _u_lim2 = em.generate(LlmReq(prompt="hi again", num_predict=128))
    assert ex_lim2.status == ParseStatus.REFUSED
    assert calls["n"] == 1


def test_fallback_clamps_ergo_budget_and_experiential_cooldown(monkeypatch: Any) -> None:
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.experiential import ExperientialModel
    from reinmann.llm.providers.fallback import FallbackModel

    class RateLimitedPrimary(ExperientialModel):
        def _get_client(self) -> Any:
            class C:
                class chat:
                    class completions:
                        @staticmethod
                        def create(**_kw: Any) -> Any:
                            raise RuntimeError("429 daily free limit reached")
            return C()

    seen_budgets: list[int] = []

    class NonErgoSecondary:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
            seen_budgets.append(int(req.num_predict))
            return Extracted(ParseStatus.OK, raw="ok", cleaned="ok"), Usage(served_model=self.model_id)

    fb = FallbackModel(RateLimitedPrimary(api_key="k"), NonErgoSecondary(), "explabs-ergo-1.0-free", "kimi-k3.1-pro")
    ex, _u = fb.generate(LlmReq(prompt="test", num_predict=65536))
    assert ex.status == ParseStatus.OK
    assert seen_budgets == [16384]

    # Shared org-wide daily cooldown propagates across fresh ExperientialModel instances & models
    org_calls = {"n": 0}
    m1 = ExperientialModel(model_id="deepseek-v4.1-flash:free", api_key="org-shared-test-key")
    m2 = ExperientialModel(model_id="gpt-6-luna:free", api_key="org-shared-test-key")

    class OrgLimitClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> Any:
                    org_calls["n"] += 1
                    raise RuntimeError("429 org_token_rate_limit_day: Free core models share 1,000,000 tokens per UTC day")

    monkeypatch.setattr(m1, "_get_client", lambda: OrgLimitClient())
    monkeypatch.setattr(m2, "_get_client", lambda: OrgLimitClient())
    ex_m1, _ = m1.generate(LlmReq(prompt="hi", num_predict=128))
    assert ex_m1.status == ParseStatus.REFUSED
    assert org_calls["n"] == 1
    ex_m2, _ = m2.generate(LlmReq(prompt="hi2", num_predict=128))
    assert ex_m2.status == ParseStatus.REFUSED
    assert org_calls["n"] == 1

    # Sticky fallback avoids re-hanging on overloaded primary within the same wave and disables thinking
    kimi_calls = {"n": 0}
    seen_think: list[Any] = []

    class HungKimiPrimary:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
            kimi_calls["n"] += 1
            raise TimeoutError("NVIDIA NIM stream wall timeout (300s)")

    class FastStepBackup:
        model_id = "stepfun-ai/step-5-preview"
        family = "stepfun"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
            seen_think.append(req.enable_thinking)
            return Extracted(ParseStatus.OK, raw="ok", cleaned="ok"), Usage(served_model=self.model_id)

    fb_sticky = FallbackModel(HungKimiPrimary(), FastStepBackup(), "kimi-k3.1-pro", "step-5-preview")
    ex1, _ = fb_sticky.generate(LlmReq(prompt="p1", num_predict=16384, enable_thinking=None))
    ex2, _ = fb_sticky.generate(LlmReq(prompt="p2", num_predict=16384, enable_thinking=None))
    assert ex1.status == ParseStatus.OK and ex2.status == ParseStatus.OK
    assert kimi_calls["n"] == 1
    assert seen_think == [False, False]


def test_mathlib_search_indexing_error_lookup_and_explorer_injection(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch

    ldir = _make_fake_lean_dir(tmp_path)
    dim_file = ldir / ".lake" / "packages" / "mathlib" / "Mathlib" / "LinearAlgebra" / "Dimension" / "Finite.lean"
    dim_file.parent.mkdir(parents=True, exist_ok=True)
    dim_file.write_text(
        "namespace Module\n"
        "/-- Finrank is zero iff module is subsingleton. -/\n"
        "theorem finrank_eq_zero_iff_rank_zero (R M : Type*) : True := trivial\n"
        "end Module\n"
        "theorem LinearMap.toAddMonoidHom_eq (f : Nat) : f = f := rfl\n",
        encoding="utf-8",
    )
    (ldir / "BSD" / "Verified" / "V_Sample.lean").write_text(
        "namespace BSD.Verified.V_Sample\n"
        "theorem bsd_local_helper : True := trivial\n"
        "end BSD.Verified.V_Sample\n",
        encoding="utf-8",
    )

    searcher = BSDMathlibSearch(ldir, tmp_path / "mathlib_index.sqlite")
    stats = searcher.ensure_index()
    assert stats["indexed_count"] >= 2

    hits = searcher.search("finrank rank zero", limit=5)
    assert any("finrank_eq_zero_iff_rank_zero" in h["full_name"] for h in hits)

    verified_hits = searcher.search("bsd_local_helper", limit=5)
    assert any(h["source"] == "verified" and "bsd_local_helper" in h["full_name"] for h in verified_hits)

    err_hits = searcher.lookup_for_compiler_errors(
        "error: Unknown constant `Module.finrank_eq_zero_of_finite`\n"
        "error: `toAddMonoidHom` is not a field of structure `LinearMap`"
    )
    assert any("finrank_eq_zero_iff_rank_zero" in h["full_name"] for h in err_hits)
    assert BSDMathlibSearch.extract_search_queries("[MATHLIB_SEARCH]: bsd_local_helper") == ["bsd_local_helper"]

    dag = BSDProofDAG(tmp_path / "dag.json")
    dag.nodes["SEED_WEAK_BSD_GIVEN_CONT"].lean_type = "finrank_eq_zero_iff_rank_zero"
    dag.save()
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")

    seen_prompts: list[str] = []

    class TwoTurnModel:
        model_id = "experiential/gpt-6-luna:free"
        family = "gpt_6"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            seen_prompts.append(req.prompt)
            if len(seen_prompts) == 1:
                txt = (
                    "[IDEA]: First try.\n"
                    "[MATHLIB_SEARCH]: bsd_local_helper\n"
                    "[MODE]: DIRECT_CLOSE\n"
                    "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.T1\ntheorem t1 : True := by sorry_fake\nend BSD.Verified.T1\n```"
                )
            else:
                txt = (
                    "[IDEA]: Fixed with Mathlib lookup.\n"
                    "[MODE]: DIRECT_CLOSE\n"
                    "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.T2\ntheorem t2 : True := trivial\nend BSD.Verified.T2\n```"
                )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class TwoTurnWall:
        def __init__(self) -> None:
            self.lean_dir = ldir
            self.calls = 0

        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            self.calls += 1
            if self.calls == 1:
                return WallSubmissionResult(
                    accepted=False,
                    stage_reached="GATE_3_LAKE_BUILD",
                    rejection_code="LEAN_COMPILE_ERROR",
                    rejection_detail="Unknown constant `Module.finrank_eq_zero_of_finite`",
                )
            return WallSubmissionResult(
                accepted=True,
                stage_reached="GATE_7_PROMOTED",
                promoted_module="BSD.Verified.V_Fixed",
                chosen_theorem="BSD.Verified.T2.t2",
                claimed_target=kwargs.get("challenge_target", "WeakBSDAll"),
            )

    explorer = BSDZeroEscapeExplorer(TwoTurnWall(), dag, journal, knowledge, mathlib_search=searcher)  # type: ignore[arg-type]
    res = explorer.run_node_attempt(
        TwoTurnModel(),
        attempt_id="ATT_ML",
        node_id="SEED_WEAK_BSD_GIVEN_CONT",
        max_turns=2,
    )
    assert res["accepted"] is True
    assert len(seen_prompts) == 2
    assert "RELEVANT LOCAL MATHLIB & VERIFIED BSD DECLARATIONS" in seen_prompts[0]
    assert "finrank_eq_zero_iff_rank_zero" in seen_prompts[0]
    assert "AUTO-LOOKUP MATHLIB MATCHES FOR ERRORS & QUERIES" in seen_prompts[1]
    assert "bsd_local_helper" in seen_prompts[1]


def test_mathlib_search_indexes_rh_grh_corpus_and_isolates_compiler_lookup(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch

    ldir = _make_fake_lean_dir(tmp_path)
    math_file = ldir / ".lake" / "packages" / "mathlib" / "Mathlib" / "Algebra" / "Selmer.lean"
    math_file.parent.mkdir(parents=True, exist_ok=True)
    math_file.write_text(
        "theorem mathlib_selmer_rank_bound (n : Nat) : n = n := rfl\n",
        encoding="utf-8",
    )
    rh_lean_dir = tmp_path / "rh_grh_src"
    (rh_lean_dir / "Lib").mkdir(parents=True, exist_ok=True)
    (rh_lean_dir / "Lib" / "Rallis.lean").write_text(
        "namespace RH.GRH\ntheorem rallis_inner_product_selmer_bound (n : Nat) : n = n := rfl\nend RH.GRH\n",
        encoding="utf-8",
    )
    rh_notes_dir = tmp_path / "rh_notes"
    rh_notes_dir.mkdir(parents=True, exist_ok=True)
    (rh_notes_dir / "notes.md").write_text(
        "# Kudla Seesaw and Rallis Formula\nConnects theta lift inner products to central L-values.\n",
        encoding="utf-8",
    )

    searcher = BSDMathlibSearch(
        ldir,
        tmp_path / "mathlib_v2.sqlite",
        rh_grh_lean_dirs=[(rh_lean_dir, "RH.GRH")],
        rh_grh_notes_dir=rh_notes_dir,
    )
    stats = searcher.ensure_index()
    assert stats["schema_version"] == "2"
    assert stats["rh_grh_lean_count"] >= 1
    assert stats["rh_grh_notes_count"] >= 1

    # Compiler error auto-lookup MUST strictly isolate to importable Lean sources (never RH/GRH corpus!)
    err_hits = searcher.lookup_for_compiler_errors("Unknown constant `selmer_rank_bound`")
    assert err_hits
    assert all(h["source"] in BSDMathlibSearch.IMPORTABLE_LEAN_SOURCES for h in err_hits)
    assert not any("rallis_inner_product_selmer_bound" in h["full_name"] for h in err_hits)

    # Dedicated RH/GRH search finds both Lean proofs and Markdown notes
    rh_hits = searcher.search_rh_grh_corpus("rallis selmer")
    assert any("rallis_inner_product_selmer_bound" in h["full_name"] for h in rh_hits)
    note_hits = searcher.search_rh_grh_corpus("Kudla Seesaw theta")
    assert any(h["source"] == "rh_grh_notes" and "Kudla Seesaw" in h["full_name"] for h in note_hits)
    assert BSDMathlibSearch.extract_rh_search_queries("[RH_SEARCH]: Kudla Seesaw") == ["Kudla Seesaw"]


def test_literature_scout_parsing_caching_cooldown_and_explorer_injection(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import json as _json
    import urllib.error
    from reinmann.experiments.bsd_literature_scout import BSDLiteratureScout

    scout = BSDLiteratureScout(tmp_path / "lit_cache.json")
    calls = {"openalex": 0, "crossref": 0, "arxiv": 0}

    def fake_http_get(url: str) -> str:
        if "api.openalex.org" in url:
            calls["openalex"] += 1
            return _json.dumps({
                "results": [{
                    "id": "https://openalex.org/W12345",
                    "title": "Higher Rank Heegner Points and Euler Systems for BSD",
                    "publication_year": 2025,
                    "doi": "https://doi.org/10.1000/bsd.2025",
                    "cited_by_count": 14,
                    "authorships": [{"author": {"display_name": "L. Alpoge"}}],
                    "best_oa_location": {"landing_page_url": "https://example.org/bsd2025"},
                    "abstract_inverted_index": {
                        "Euler": [0], "systems": [1], "bound": [2], "Selmer": [3], "rank": [4]
                    },
                }]
            })
        if "api.crossref.org" in url:
            calls["crossref"] += 1
            return _json.dumps({
                "message": {
                    "items": [{
                        "DOI": "10.1000/cr.99",
                        "title": ["Parity of Selmer Ranks under GRH"],
                        "author": [{"given": "T.", "family": "Dokchitser"}],
                        "published-print": {"date-parts": [[2024]]},
                        "is-referenced-by-count": 42,
                        "abstract": "<jats:p>Unconditional parity via effective Chebotarev.</jats:p>",
                    }]
                }
            })
        calls["arxiv"] += 1
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(scout, "_http_get_text", fake_http_get)
    res1 = scout.scout_for_node(
        "SEED_WEAK_BSD_GIVEN_CONT_HIGHERRANKLEOR_STEP2",
        "Higher rank BSD",
        "meromorphicOrderAt L 1 = Module.finrank ℤ E.Point",
        max_papers=5,
    )
    assert res1["cached"] is False
    assert res1["newly_added"] == 2
    assert calls["arxiv"] == 1  # Cooldown tripped on first 403, skipped on 2nd query
    # Immediate second call uses TTL cache (zero extra HTTP calls)
    oa_calls_before = calls["openalex"]
    res2 = scout.scout_for_node(
        "SEED_WEAK_BSD_GIVEN_CONT_HIGHERRANKLEOR_STEP2",
        "Higher rank BSD",
        "meromorphicOrderAt L 1 = Module.finrank ℤ E.Point",
        max_papers=5,
    )
    assert res2["cached"] is True
    assert calls["openalex"] == oa_calls_before

    # Verify prompt injection into BSDZeroEscapeExplorer
    ldir = _make_fake_lean_dir(tmp_path)
    dag = BSDProofDAG(tmp_path / "dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    captured_prompts: list[str] = []

    class DummyModel:
        model_id = "experiential/gpt-6-luna:free"
        family = "gpt_6"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            captured_prompts.append(req.prompt)
            txt = (
                "[IDEA]: Combine Selmer parity paper with GRH Chebotarev.\n"
                "[MODE]: DIRECT_CLOSE\n"
                "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.Lit1\ntheorem ok_lit : True := trivial\nend BSD.Verified.Lit1\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class OkLitWall:
        lean_dir = ldir

        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=True,
                stage_reached="GATE_7_PROMOTED",
                promoted_module="BSD.Verified.V_Lit",
                chosen_theorem="BSD.Verified.Lit1.ok_lit",
                claimed_target=kwargs.get("challenge_target", "WeakBSDAll"),
            )

    explorer = BSDZeroEscapeExplorer(OkLitWall(), dag, journal, knowledge, literature_scout=scout)  # type: ignore[arg-type]
    out = explorer.run_node_attempt(
        DummyModel(),
        attempt_id="ATT_LIT",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=1,
    )
    assert out["accepted"] is True
    assert "LIVE EXTERNAL LITERATURE SCOUT" in captured_prompts[0]
    assert "Higher Rank Heegner Points" in captured_prompts[0]


def test_weak_bsd_only_scheduler_skips_strong_bsd_even_when_mw_closed(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    # Close every node EXCEPT ROOT_STRONG_BSD and SEED_HASSE_WEIL_RAT (including Mordell-Weil!)
    dag.mark_closed("SEED_MORDELL_WEIL_FINITE", "BSD.Verified.V_MW", "mw_thm")
    picked = dag.acquire_open_nodes(count=20)
    picked_ids = [n.node_id for n in picked]
    assert "ROOT_STRONG_BSD" not in picked_ids

    # Phase 1 kuralı: yalnız Strong'a ait hedef SABİTLENMİŞ OLSA BİLE Weak işçisine seçilmez.
    # (Eski davranış: pin seçimi geçersiz kılıyordu — WEAK_BSD_PLAN.md Faz 1 madde 3 ile yasaklandı.)
    dag.pin_node("ROOT_STRONG_BSD", True)
    sel = dag.select_targets(count=1, weak_bsd_only=True)
    assert "ROOT_STRONG_BSD" not in [n.node_id for n in sel["nodes"]]
    assert "ROOT_STRONG_BSD" not in sel["report"]["eligible"]
    assert sel["report"]["excluded"]["ROOT_STRONG_BSD"]["reason"] == "strong-only"


def test_idea_lab_multi_source_architectural_seed_log_and_no_truncation(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab

    lab = BSDIdeaLab(tmp_path / "idea_lab.json")
    seeded = lab.seed_architectural_matrix(run_python=True)
    assert len(seeded) == 6
    assert all(it.python_passed is True for it in seeded)
    assert all(len(it.sources) >= 3 for it in seeded)
    assert lab.seed_architectural_matrix(run_python=True) == []  # Idempotent

    log_path = tmp_path / "architectural_ideas_log.md"
    assert log_path.exists()
    log_txt = log_path.read_text(encoding="utf-8")
    assert "IDEA_ARCH_01" in log_txt and "IDEA_ARCH_06" in log_txt

    # Verify rh_corpus_ctx and literature_ctx are NOT lost even when knowledge_ctx exceeds 5000 chars
    synth_prompts: list[str] = []

    class CaptureModel:
        model_id = "experiential/gpt-6-luna:free"
        family = "gpt_6"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            synth_prompts.append(req.prompt)
            if "R:SKEPTIC" in req.system:
                txt = '{"verdict": "PROMISING", "critique": "Solid 4-domain bridge."}'
            else:
                txt = (
                    '[{"title": "Grand 4-Domain Synthesis", '
                    '"sources": ["RallisFormula", "Nekovar", "Garrett", "HeightLe"], '
                    '"bridge_mechanism": "Combines 4 tools.", '
                    '"proposed_lemma_sketch": "True", '
                    '"python_test": "print(\'PASS\')"}]'
                )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    node = BSDProofDAG(tmp_path / "dag.json").get_node("SEED_WEAK_BSD_GIVEN_CONT")
    assert node is not None
    created = lab.run_synthesis_session(
        model=CaptureModel(),
        node=node,
        knowledge_ctx="X" * 9000,
        rh_corpus_ctx="UNIQUE_RH_FTS5_TOKEN_987",
        literature_ctx="UNIQUE_LIVE_LIT_TOKEN_654",
    )
    assert len(created) == 1
    assert len(created[0].sources) == 4
    assert "UNIQUE_RH_FTS5_TOKEN_987" in synth_prompts[0]
    assert "UNIQUE_LIVE_LIT_TOKEN_654" in synth_prompts[0]


def test_wall_blocks_generic_algebra_leaf_and_false_universalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ldir = _make_fake_lean_dir(tmp_path)
    wall = BSDKernelSubmissionWall(lean_dir=ldir, reports_dir=tmp_path / "rep")
    monkeypatch.setattr(wall, "ensure_initialized", lambda: None)

    # 1. Generic abstract-algebra helper leaf with no elliptic-curve / L-function content MUST be rejected
    r_alg = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="ALG_TEST",
        node_type_expr="∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], Module.Finite ℤ E.Point",
        subgoals=[
            {
                "id": "S1",
                "title": "generic group lemma",
                "lean_type": "∀ (M : Type) [AddCommGroup M], Finite M → Module.finrank ℤ M = 0",
            },
            {
                "id": "S2",
                "title": "actual elliptic target",
                "lean_type": "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], Finite E.Point",
            },
        ],
    )
    assert not r_alg.accepted
    assert r_alg.rejection_code == "REDUCTION_GENERIC_ALGEBRA_LEAF"

    # 2. Exact W0055 false universalization (`∃ n φ, Finite φ.ker ∧ ...` split into `∃ n φ` + `∀ n φ → n ≤ ord`) MUST be rejected
    parent_ex = (
        "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), "
        "HasseWeil.HasMeromorphicContinuation E L → Module.Finite ℤ E.Point → "
        "∃ (n : ℕ) (φ : E.Point →+ (Fin n → ℤ)), Finite φ.ker ∧ ((n : ℤ) : WithTop ℤ) ≤ meromorphicOrderAt L 1"
    )
    r_fu = wall.submit_dag_verified_reduction(
        "import Statement\ntheorem t : True := trivial",
        node_id="W0055_FALSE_SPLIT",
        node_type_expr=parent_ex,
        subgoals=[
            {
                "id": "KUMMERDETECTOR",
                "title": "Construct detector",
                "lean_type": (
                    "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], Module.Finite ℤ E.Point → "
                    "∃ (n : ℕ) (φ : E.Point →+ (Fin n → ℤ)), Finite φ.ker"
                ),
            },
            {
                "id": "KUMMERORDERBOU",
                "title": "False universal bound",
                "lean_type": (
                    "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), "
                    "HasseWeil.HasMeromorphicContinuation E L → Module.Finite ℤ E.Point → "
                    "∀ (n : ℕ) (φ : E.Point →+ (Fin n → ℤ)), Finite φ.ker → ((n : ℤ) : WithTop ℤ) ≤ meromorphicOrderAt L 1"
                ),
            },
        ],
    )
    assert not r_fu.accepted
    assert r_fu.stage_reached == "GATE_4_5_ANTI_VACUITY"
    assert r_fu.rejection_code == "REDUCTION_FALSE_UNIVERSALIZATION"


def test_dag_prune_reduction_and_skeptic_subgoal_audit_blocks_false_split(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
    from reinmann.experiments.bsd_proof_dag import MAX_DAG_DEPTH

    assert MAX_DAG_DEPTH == 4
    dag = BSDProofDAG(tmp_path / "dag.json")
    children = dag.mark_reduced(
        "SEED_HASSE_WEIL_RAT",
        reduction_theorem="BSD.Verified.Fake.red",
        reduction_module="BSD.Verified.Fake",
        subgoals=[
            {"id": "C1", "title": "child 1", "lean_type": "∀ (E : WeierstrassCurve.Affine ℚ), True"},
            {"id": "C2", "title": "child 2", "lean_type": "∀ (E : WeierstrassCurve.Affine ℚ), E.Point = E.Point"},
        ],
    )
    assert len(children) == 2
    assert dag.get_node("SEED_HASSE_WEIL_RAT").status == "REDUCED"
    pruned = dag.prune_reduction("SEED_HASSE_WEIL_RAT", reason="false split test")
    assert len(pruned) == 2
    assert dag.get_node("SEED_HASSE_WEIL_RAT").status == "OPEN"
    assert all(cid not in dag.nodes for cid in pruned)

    # Verify Skeptic subgoal audit rejects BEFORE wall.submit_dag_verified_reduction runs
    ldir = _make_fake_lean_dir(tmp_path)
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    lab = BSDIdeaLab(tmp_path / "idea_lab.json")
    wall_calls = {"reduction": 0}

    class SpyWall:
        lean_dir = ldir

        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_verified_reduction(self, *_a: Any, **_kw: Any) -> WallSubmissionResult:
            wall_calls["reduction"] += 1
            return WallSubmissionResult(accepted=True, stage_reached="GATE_7_PROMOTED")

    class SkepticRejectModel:
        model_id = "experiential/gpt-6-luna:free"
        family = "gpt_6"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            if "R:SKEPTIC" in req.system:
                txt = '{"verdict": "REJECT", "code": "FALSE_SUBGOAL", "critique": "Zero-padded phi violates bound."}'
            elif "R:HYPOTHESIS_SYNTHESIZER" in req.system:
                txt = "[]"
            else:
                txt = (
                    "[IDEA]: Split existential.\n"
                    "[MODE]: VERIFIED_REDUCTION\n"
                    "[SUBGOALS]:\n"
                    '```json\n[{"id":"S1","title":"t1","lean_type":"∀ E, True"},{"id":"S2","title":"t2","lean_type":"∀ E, True"}]\n```\n'
                    "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.S\ntheorem r : True := trivial\nend BSD.Verified.S\n```"
                )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    explorer = BSDZeroEscapeExplorer(
        SpyWall(),  # type: ignore[arg-type]
        dag,
        journal,
        knowledge,
        idea_lab=lab,
        enable_idea_synthesis=True,
    )
    res = explorer.run_node_attempt(
        SkepticRejectModel(),
        attempt_id="ATT_SKP",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=1,
    )
    assert res["accepted"] is False
    assert wall_calls["reduction"] == 0
    assert res["turn_history"][0]["rejection_code"] == "SKEPTIC_FALSE_SUBGOAL"


def test_cross_model_interrogation_challenge_defense_final_ruling(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab

    ldir = _make_fake_lean_dir(tmp_path)
    dag = BSDProofDAG(tmp_path / "dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    lab = BSDIdeaLab(tmp_path / "idea_lab.json")
    wall_calls = {"reduction": 0}

    class SpyWall:
        lean_dir = ldir

        def build_context_summary(self) -> str:
            return "ctx"

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_verified_reduction(self, *_a: Any, **_kw: Any) -> WallSubmissionResult:
            wall_calls["reduction"] += 1
            return WallSubmissionResult(
                accepted=True,
                stage_reached="GATE_7_PROMOTED",
                promoted_module="BSD.Verified.V_CrossExam",
                chosen_theorem="BSD.Verified.C.r",
            )

    class ProposerModel:
        model_id = "moonshotai/kimi-k3.1-pro"
        family = "kimi_k3"

        def __init__(self, strong_defense: bool) -> None:
            self.strong_defense = strong_defense
            self.defense_calls = 0

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            if "adversarial cross-examination" in req.system:
                self.defense_calls += 1
                txt = (
                    "Canonical height is uniquely fixed on the quotient and zero-padded maps are excluded by hypothesis h_inj."
                    if self.strong_defense
                    else "We admit phi ⊕ 0 fails the upper bound; the quantifier needs fixing."
                )
            elif "R:HYPOTHESIS_SYNTHESIZER" in req.system:
                txt = "[]"
            else:
                txt = (
                    "[IDEA]: Proposed reduction.\n"
                    "[MODE]: VERIFIED_REDUCTION\n"
                    "[SUBGOALS]:\n"
                    '```json\n[{"id":"S1","title":"t1","lean_type":"∀ E, True"},{"id":"S2","title":"t2","lean_type":"∀ E, True"}]\n```\n'
                    "[LEAN4_PROOF]:\n```lean\nimport Statement\nnamespace BSD.Verified.C\ntheorem r : True := trivial\nend BSD.Verified.C\n```"
                )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    class RefereeModel:
        model_id = "stepfun-ai/step-5-preview"
        family = "stepfun"

        def __init__(self) -> None:
            self.round_calls = 0

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            self.round_calls += 1
            if "final binding ruling" in req.system:
                allow = "excluded by hypothesis h_inj" in req.prompt
                txt = (
                    '{"verdict": "ALLOW", "code": "OK", "critique": "Defense closes the quantifier gap cleanly."}'
                    if allow
                    else '{"verdict": "REJECT", "code": "FALSE_SUBGOAL", "critique": "Proposer conceded counterexample."}'
                )
            else:
                txt = (
                    '{"verdict": "CHALLENGE", "code": "SUSPICIOUS_GAP", '
                    '"questions": ["Does zero-padded phi break subgoal 2?"], '
                    '"critique": "Quantifier may allow high-dimensional zero-padding."}'
                )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(served_model=self.model_id)

    explorer = BSDZeroEscapeExplorer(
        SpyWall(),  # type: ignore[arg-type]
        dag,
        journal,
        knowledge,
        idea_lab=lab,
        enable_idea_synthesis=True,
    )

    # Case A: CHALLENGE -> weak defense -> REJECT (Lean build skipped!)
    prop_weak = ProposerModel(strong_defense=False)
    ref_a = RefereeModel()
    res_a = explorer.run_node_attempt(
        prop_weak,
        attempt_id="ATT_XA",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=1,
        referee_model=ref_a,
    )
    assert res_a["accepted"] is False
    assert prop_weak.defense_calls == 1
    assert ref_a.round_calls == 2
    assert wall_calls["reduction"] == 0
    tr_a = res_a["turn_history"][0]["subgoal_audit"]
    assert tr_a["initial_verdict"] == "CHALLENGE" and tr_a["final_verdict"] == "REJECT"
    assert "Does zero-padded phi break subgoal 2?" in tr_a["questions"][0]

    # Case B: CHALLENGE -> strong defense -> ALLOW -> proceeds to reduction & closes!
    prop_strong = ProposerModel(strong_defense=True)
    ref_b = RefereeModel()
    res_b = explorer.run_node_attempt(
        prop_strong,
        attempt_id="ATT_XB",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=1,
        referee_model=ref_b,
    )
    assert res_b["accepted"] is True
    assert prop_strong.defense_calls == 1
    assert ref_b.round_calls == 2
    assert wall_calls["reduction"] == 1
    assert res_b["turn_history"][0]["subgoal_audit"]["final_verdict"] == "ALLOW"


def test_fallback_extended_timeout_sticky_and_nim_idle_timeout() -> None:
    import time
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.fallback import FallbackModel
    from reinmann.llm.providers.nvidia_nim import NvidiaNimModel

    seen_think: list[Any] = []

    class NonKimiPrimary:
        model_id = "deepseek-v4.1-flash:free"
        family = "deepseek_v4"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, _req: LlmReq) -> tuple[Extracted, Usage]:
            raise TimeoutError("Read timed out")

    class NonKimiSecondary:
        model_id = "stepfun-ai/step-5-preview"
        family = "stepfun"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
            seen_think.append(req.enable_thinking)
            return Extracted(ParseStatus.OK, raw="ok", cleaned="ok"), Usage(served_model=self.model_id)

    fb = FallbackModel(NonKimiPrimary(), NonKimiSecondary(), "explabs-deepseek-v4.1-flash-free", "step-5-preview")
    t_before = time.monotonic()
    ex, _ = fb.generate(LlmReq(prompt="hi", num_predict=4096, enable_thinking=None))
    assert ex.status == ParseStatus.OK
    assert fb._sticky_until >= t_before + 1500.0
    assert seen_think == [False]

    # Non-kimi NvidiaNimModel aborts stalled stream on idle_timeout_s and closes stream
    stalled_closed = {"flag": False}
    stop_stream = False

    class StalledStream:
        def __iter__(self):
            while not stop_stream:
                time.sleep(0.05)
                if False:
                    yield None

        def close(self) -> None:
            nonlocal stop_stream
            stop_stream = True
            stalled_closed["flag"] = True

    class FakeChat:
        class completions:
            @staticmethod
            def create(**_kw: Any) -> StalledStream:
                return StalledStream()

    class FakeClient:
        chat = FakeChat()

    nim = NvidiaNimModel(
        model_id="stepfun-ai/step-5-preview",
        api_key="k",
        timeout=30,
        idle_timeout_s=0.25,
    )
    with pytest.raises(TimeoutError, match="idle timeout"):
        nim._create(FakeClient(), {"model": "stepfun-ai/step-5-preview", "messages": []})
    assert stalled_closed["flag"] is True


def test_dag_higher_rank_focus_skips_classical_unless_pinned(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_proof_dag import BsdNode

    dag = BSDProofDAG(tmp_path / "dag.json")
    dag.nodes["SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER"] = BsdNode(
        node_id="SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER",
        parent_id="SEED_WEAK_BSD_GIVEN_CONT",
        title="Higher order: analytic order <= algebraic rank",
        lean_type="∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], True",
        depth=2,
        status="OPEN",
    )
    dag.node_order.append("SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER")
    dag.save()

    # With higher_rank_focus=True, classical textbook seeds (Hasse-Weil, Mordell-Weil, Order-0/1) are skipped
    chosen = dag.acquire_open_nodes(count=5, weak_bsd_only=True, higher_rank_focus=True)
    chosen_ids = {n.node_id for n in chosen}
    assert chosen_ids
    assert "SEED_HASSE_WEIL_RAT" not in chosen_ids
    assert "SEED_MORDELL_WEIL_RAT" not in chosen_ids
    assert "SEED_MORDELL_WEIL_FINITE" not in chosen_ids
    assert "SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO" not in chosen_ids
    assert "SEED_WEAK_BSD_GIVEN_CONT_ORDERONE" not in chosen_ids
    assert "SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER" in chosen_ids

    # Faz 1.1: sabitleme yalnız uygun aday kümesinde SIRALAMAYI etkiler; klasik hedefi
    # yüksek rank işçisine sokmaz (eski davranış: pin seçimi geçersiz kılıyordu).
    dag.pin_node("SEED_HASSE_WEIL_RAT", True)
    pinned_hr = dag.select_targets(count=1, weak_bsd_only=True, higher_rank_focus=True)
    assert "SEED_HASSE_WEIL_RAT" not in [n.node_id for n in pinned_hr["nodes"]]
    assert pinned_hr["report"]["excluded"]["SEED_HASSE_WEIL_RAT"]["reason"] == "classical-node"
    # Klasik işçi aynı sabitlenmiş hedefi alabilir.
    pinned_cls = dag.select_targets(count=1, weak_bsd_only=True, classical_only=True)
    assert pinned_cls["nodes"][0].node_id == "SEED_HASSE_WEIL_RAT"
    dag.pin_node("SEED_HASSE_WEIL_RAT", False)

    # Reversibility 2: higher_rank_focus=False allows classical nodes normally
    all_weak = dag.acquire_open_nodes(count=12, weak_bsd_only=True, higher_rank_focus=False)
    assert "SEED_HASSE_WEIL_RAT" in {n.node_id for n in all_weak}


def test_bsd_ec_benchmark_curves_group_law_ap_and_idea_lab_preamble(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_ec_benchmark import BENCHMARK_CURVES, get_curve, matrix_det
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab

    for label, curve in BENCHMARK_CURVES.items():
        pts = curve.generator_points()
        assert len(pts) == curve.rank, f"Generator count mismatch on {label}"
        for P in pts:
            assert curve.is_on_curve(P), f"Point {P} not on {label}"
            assert curve.add(P, curve.neg(P)) is None
            assert curve.mul(0, P) is None
            assert curve.mul(1, P) == P
            assert curve.mul(-2, P) == curve.neg(curve.add(P, P))
            assert curve.canonical_height_approx(P, steps=3) > 0.0

    c11 = get_curve("11a1")
    assert (c11.ap(2), c11.ap(3), c11.ap(5), c11.ap(7)) == (-2, -1, 1, -2)

    c37 = get_curve("37a1")
    assert (c37.ap(2), c37.ap(3), c37.ap(5)) == (-2, -3, -2)

    c389 = get_curve("389a1")
    assert (c389.ap(2), c389.ap(3), c389.ap(5)) == (-2, -2, -3)
    p1, p2 = c389.generator_points()
    p_sum = c389.add(p1, p2)
    assert c389.is_on_curve(p_sum)
    assert c389.add(c389.add(p1, p2), p1) == c389.add(p1, c389.add(p2, p1))
    assert matrix_det(c389.regulator_matrix(steps=3)) > 0.01

    c5077 = get_curve("5077a1")
    assert matrix_det(c5077.regulator_matrix(steps=3)) > 0.05
    an = c389.an_series(10)
    assert an[1] == 1 and an[2] == -2 and an[3] == -2 and an[6] == 4

    # Verify Idea Lab executes real curve scratchpad test automatically via preamble
    lab = BSDIdeaLab(tmp_path / "idea_lab.json")
    idea = lab.add_idea(
        node_id="SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER",
        title="Real Cremona regulator positivity check",
        sources=["Cremona 389a1", "Cremona 5077a1", "Néron-Tate regulator"],
        bridge_mechanism="Check rank-2 and rank-3 nondegenerate height Gram matrices.",
        python_code=(
            "c2 = get_curve('389a1')\n"
            "c3 = get_curve('5077a1')\n"
            "assert matrix_det(c2.regulator_matrix(steps=3)) > 0.0\n"
            "assert matrix_det(c3.regulator_matrix(steps=3)) > 0.0\n"
            "print('PASS')\n"
        ),
        run_python=True,
    )
    assert idea.python_passed is True
    assert "PASS" in idea.python_output


def test_bsd_ec_benchmark_rank2_433a1_and_rank4_234446a1() -> None:
    from reinmann.experiments.bsd_ec_benchmark import get_curve, matrix_det

    c433 = get_curve("433a1")
    assert c433.rank == 2 and len(c433.generator_points()) == 2
    for pt in c433.generator_points():
        assert c433.is_on_curve(pt)
    assert matrix_det(c433.regulator_matrix(steps=3)) > 0.1

    c234446 = get_curve("234446a1")
    assert c234446.rank == 4 and len(c234446.generator_points()) == 4
    pts4 = c234446.generator_points()
    for pt in pts4:
        assert c234446.is_on_curve(pt)
        assert c234446.add(pt, c234446.neg(pt)) is None
    assert matrix_det(c234446.regulator_matrix(steps=3)) > 1.0


def test_blueprint_engine_and_bottom_up_micro_ladder_priority(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from reinmann.experiments.bsd_blueprint import BSDBlueprint
    from reinmann.experiments.bsd_idea_lab import BSDIdeaLab
    from reinmann.experiments.bsd_proof_dag import BsdNode
    from reinmann.web.bsd_dashboard import create_bsd_dashboard_app

    dag = BSDProofDAG(tmp_path / "dag.json")
    dag.nodes["SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER"] = BsdNode(
        node_id="SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER",
        parent_id="SEED_WEAK_BSD_GIVEN_CONT",
        title="Deep arithmetic higher order <= rank",
        lean_type="∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic] (L : ℂ → ℂ), HasseWeil.HasMeromorphicContinuation E L → True",
        depth=2,
        status="OPEN",
    )
    dag.nodes["ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP"] = BsdNode(
        node_id="ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP",
        parent_id="ROOT_WEAK_BSD_DIRECT",
        title="Pure analytic Taylor normal form",
        lean_type="∀ (L : ℂ → ℂ), Meromorphic L → meromorphicOrderAt L 1 ≠ ⊤ → True",
        depth=4,
        status="OPEN",
    )
    dag.node_order.extend([
        "SEED_WEAK_BSD_GIVEN_CONT_HIGHERORDERLER",
        "ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP",
    ])
    dag.save()

    # Bottom-up micro-ladder priority puts pure analytic/algebra leaves ahead of deep arithmetic walls
    picked = dag.acquire_open_nodes(count=1, weak_bsd_only=True, higher_rank_focus=True)
    assert picked[0].node_id == "ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP"

    lab = BSDIdeaLab(tmp_path / "idea_lab.json")
    lab.seed_architectural_matrix(run_python=False)
    bp = BSDBlueprint(tmp_path / "blueprint.json")
    payload = bp.sync(lab, dag)
    assert (tmp_path / "blueprint.json").exists()
    assert (tmp_path / "BSD_BLUEPRINT.md").exists()
    assert set(payload["tracks"].keys()) == {
        "TRACK_A_KUDLA_RALLIS_HGZ",
        "TRACK_B_PARITY_TWIST_INDUCTION",
        "TRACK_C_GARRETT_NEKOVAR_SELMER",
    }
    assert len(payload["infrastructure_audit"]) == 3
    assert any(r["node_id"] == "ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP" for r in payload["micro_ladder"])

    ldir = _make_fake_lean_dir(tmp_path)
    app = create_bsd_dashboard_app(lean_dir=ldir, reports_dir=tmp_path, runner_dir=tmp_path / "runner", uploads_dir=tmp_path / "uploads")
    client = TestClient(app)
    resp = client.get("/api/blueprint")
    assert resp.status_code == 200
    body = resp.json()
    assert "tracks" in body and "micro_ladder" in body


def test_zai_provider_free_guard_shared_concurrency_1_and_streaming(monkeypatch: Any) -> None:
    from types import SimpleNamespace
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.zai import ZaiModel
    from reinmann.llm.registry import Registry

    # Paid model blocked
    with pytest.raises(ValueError, match="Parali Z.ai modeli yasaklandi"):
        ZaiModel(model_id="glm-5.4", api_key="zai-test-key")

    # Shared process-wide concurrency=1 semaphore across models on same API key
    m1 = ZaiModel(model_id="glm-4.7-flash", api_key="zai-shared-lock-key", max_concurrency=1)
    m2 = ZaiModel(model_id="glm-4.5-flash", api_key="zai-shared-lock-key", max_concurrency=1)
    assert m1.max_concurrency == 1 and m2.max_concurrency == 1
    assert m1._semaphore is m2._semaphore

    # Streaming merges reasoning_content + content cleanly
    class FakeStream:
        def __init__(self) -> None:
            self._chunks = [
                SimpleNamespace(
                    model="glm-4.7-flash",
                    usage=None,
                    choices=[SimpleNamespace(delta=SimpleNamespace(content="", reasoning_content="step1 "), finish_reason=None)],
                ),
                SimpleNamespace(
                    model="glm-4.7-flash",
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                    choices=[SimpleNamespace(delta=SimpleNamespace(content='{"status": "OK"}', reasoning_content=""), finish_reason="stop")],
                ),
            ]

        def __iter__(self):
            return iter(self._chunks)

        def close(self) -> None:
            pass

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> FakeStream:
                    return FakeStream()

    monkeypatch.setattr(m1, "_get_client", lambda: FakeClient())
    ex, usage = m1.generate(LlmReq(prompt="Reply OK", num_predict=128))
    assert ex.ok
    assert usage.served_model == "zai/glm-4.7-flash"
    assert "step1" in ex.raw and "OK" in ex.raw

    # Registry slot resolves cleanly with max_concurrency=1
    reg = Registry()
    slot_mod = reg._create_from_slot("zai-glm-4.7-flash-free")
    assert isinstance(slot_mod, ZaiModel)
    assert slot_mod.model_id == "glm-4.7-flash"
    assert slot_mod.max_concurrency == 1
    assert slot_mod.timeout == 240
    assert slot_mod.idle_timeout_s >= 90.0

    # Z.ai unlimited 4.7-flash fallback sticky cooldown is capped at <= 120s
    import time
    from reinmann.llm.providers.fallback import FallbackModel, clear_slot_cooldowns
    clear_slot_cooldowns()
    try:
        class ZaiTimeoutPrimary:
            model_id = "glm-4.7-flash"
            family = "zai_glm"
            def health(self) -> dict[str, Any]:
                return {"ok": True}
            def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
                raise TimeoutError("Z.ai stream idle timeout (90s)")
        class ZaiBackup:
            model_id = "glm-4.5-flash"
            family = "zai_glm"
            def health(self) -> dict[str, Any]:
                return {"ok": True}
            def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
                return Extracted(ParseStatus.OK, raw="ok", cleaned="ok"), Usage(served_model=self.model_id)
        fb_zai = FallbackModel(ZaiTimeoutPrimary(), ZaiBackup(), "zai-glm-4.7-flash-free", "zai-glm-4.5-flash-free")
        before_m = time.monotonic()
        ex_fb, _ = fb_zai.generate(LlmReq(prompt="p", num_predict=64))
        assert ex_fb.status == ParseStatus.OK
        assert (fb_zai._sticky_until - before_m) <= 125.0
    finally:
        clear_slot_cooldowns()


def test_gemini_provider_streaming_503_fast_fail_and_registry(monkeypatch: Any) -> None:
    from types import SimpleNamespace
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.fallback import FallbackModel
    from reinmann.llm.providers.gemini import GeminiModel
    from reinmann.llm.registry import Registry

    gm = GeminiModel(model_id="gemini-3.5-flash-lite", api_key="gemini-test-key")

    class FakeStream:
        def __init__(self) -> None:
            self._chunks = [
                SimpleNamespace(
                    model="gemini-3.5-flash-lite",
                    usage=None,
                    choices=[SimpleNamespace(delta=SimpleNamespace(content="", reasoning_content="think "), finish_reason=None)],
                ),
                SimpleNamespace(
                    model="gemini-3.5-flash-lite",
                    usage=SimpleNamespace(prompt_tokens=8, completion_tokens=4),
                    choices=[SimpleNamespace(delta=SimpleNamespace(content='{"status": "OK"}', reasoning_content=""), finish_reason="stop")],
                ),
            ]

        def __iter__(self):
            return iter(self._chunks)

        def close(self) -> None:
            pass

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> FakeStream:
                    return FakeStream()

    monkeypatch.setattr(gm, "_get_client", lambda: FakeClient())
    ex, usage = gm.generate(LlmReq(prompt="Reply JSON", num_predict=128))
    assert ex.ok
    assert usage.served_model == "gemini/gemini-3.5-flash-lite"

    # 503 high demand fast-fails immediately without sleeping and engages FallbackModel 30m sticky cooldown
    gm_503 = GeminiModel(model_id="gemini-4-hydrogen", api_key="gemini-test-key")
    calls_503 = {"n": 0}

    class BusyClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> Any:
                    calls_503["n"] += 1
                    raise RuntimeError("Error code: 503 - high demand")

    monkeypatch.setattr(gm_503, "_get_client", lambda: BusyClient())
    fb = FallbackModel(gm_503, gm, "gemini-4-hydrogen", "gemini-3.5-flash-lite")
    ex1, _ = fb.generate(LlmReq(prompt="p1", num_predict=128))
    ex2, _ = fb.generate(LlmReq(prompt="p2", num_predict=128))
    assert ex1.ok and ex2.ok
    assert calls_503["n"] == 1

    # Registry resolves new Gemini & Gemma slots
    reg = Registry()
    for slot_id in (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash",
        "gemma-4-26b-a4b-it",
    ):
        inst = reg._create_from_slot(slot_id)
        assert isinstance(inst, GeminiModel), f"{slot_id} did not resolve to GeminiModel"


def test_gonka_provider_rpm_limit_quota_cooldown_and_registry(monkeypatch: Any) -> None:
    from types import SimpleNamespace
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.gonka import GonkaModel
    from reinmann.llm.registry import Registry

    # 1. Registry resolves gonka-glm-5.3-flash with 400K ctx and 6 RPM
    reg = Registry()
    slot_mod = reg._create_from_slot("gonka-glm-5.3-flash")
    assert isinstance(slot_mod, GonkaModel)
    assert slot_mod.model_id == "zai-org/GLM-5.3-Flash"
    assert slot_mod.max_rpm == 6
    assert slot_mod.max_context == 400000

    # 2. Shared 6 RPM limiter across instances with same key
    g1 = GonkaModel(model_id="zai-org/GLM-5.3-Flash", api_key="gonka-shared-test-key", max_rpm=6)
    g2 = GonkaModel(model_id="zai-org/GLM-5.3-Flash", api_key="gonka-shared-test-key", max_rpm=6)
    assert g1._rpm_limiter is g2._rpm_limiter

    # 3. Streaming merges reasoning + content cleanly
    class FakeStream:
        def __init__(self) -> None:
            self._chunks = [
                SimpleNamespace(
                    model="zai-org/GLM-5.3-Flash",
                    usage=None,
                    choices=[SimpleNamespace(delta=SimpleNamespace(content="", reasoning_content="step "), finish_reason=None)],
                ),
                SimpleNamespace(
                    model="zai-org/GLM-5.3-Flash",
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                    choices=[SimpleNamespace(delta=SimpleNamespace(content='{"status": "OK"}', reasoning_content=""), finish_reason="stop")],
                ),
            ]

        def __iter__(self):
            return iter(self._chunks)

        def close(self) -> None:
            pass

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> FakeStream:
                    return FakeStream()

    monkeypatch.setattr(g1, "_get_client", lambda: FakeClient())
    ex_ok, usage_ok = g1.generate(LlmReq(prompt="Reply JSON", num_predict=128))
    assert ex_ok.ok
    assert usage_ok.served_model == "gonka/zai-org/GLM-5.3-Flash"

    # 4. Monthly quota exhaustion triggers shared cooldown (0 network calls on g2)
    q_calls = {"n": 0}

    class QuotaClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> Any:
                    q_calls["n"] += 1
                    raise RuntimeError("Error code: 402 - insufficient monthly balance")

    gq1 = GonkaModel(model_id="zai-org/GLM-5.3-Flash", api_key="gonka-quota-key", max_rpm=6)
    gq2 = GonkaModel(model_id="zai-org/GLM-5.3-Flash", api_key="gonka-quota-key", max_rpm=6)
    monkeypatch.setattr(gq1, "_get_client", lambda: QuotaClient())
    monkeypatch.setattr(gq2, "_get_client", lambda: QuotaClient())

    ex_q1, _ = gq1.generate(LlmReq(prompt="p1", num_predict=128))
    ex_q2, _ = gq2.generate(LlmReq(prompt="p2", num_predict=128))
    assert ex_q1.status == ParseStatus.REFUSED
    assert ex_q2.status == ParseStatus.REFUSED
    assert q_calls["n"] == 1


def test_kilo_provider_free_guard_streaming_and_registry(monkeypatch: Any) -> None:
    from types import SimpleNamespace
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.kilo import KiloModel
    from reinmann.llm.registry import Registry

    # Paid Kilo model blocked
    with pytest.raises(ValueError, match="Parali Kilo modeli yasaklandi"):
        KiloModel(model_id="anthropic/claude-opus-4", api_key="kilo-test-key")

    km = KiloModel(model_id="kilo-auto/free", api_key="kilo-test-key")

    class FakeStream:
        def __init__(self) -> None:
            self._chunks = [
                SimpleNamespace(
                    model="nvidia/nemotron-3-ultra-550b-a55b:free",
                    usage=None,
                    choices=[SimpleNamespace(delta=SimpleNamespace(content="", reasoning="think "), finish_reason=None)],
                ),
                SimpleNamespace(
                    model="nvidia/nemotron-3-ultra-550b-a55b:free",
                    usage=SimpleNamespace(prompt_tokens=12, completion_tokens=6),
                    choices=[SimpleNamespace(delta=SimpleNamespace(content='{"status": "OK"}', reasoning=""), finish_reason="stop")],
                ),
            ]

        def __iter__(self):
            return iter(self._chunks)

        def close(self) -> None:
            pass

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**_kw: Any) -> FakeStream:
                    return FakeStream()

    monkeypatch.setattr(km, "_get_client", lambda: FakeClient())
    ex, usage = km.generate(LlmReq(prompt="Reply JSON", num_predict=128))
    assert ex.ok
    assert usage.served_model == "kilo/nvidia/nemotron-3-ultra-550b-a55b:free"

    reg = Registry()
    slot_mod = reg._create_from_slot("kilo-auto-free")
    assert isinstance(slot_mod, KiloModel)
    assert slot_mod.model_id == "kilo-auto/free"


def test_ec_benchmark_gens_alias_and_fallback_shared_slot_cooldown() -> None:
    from reinmann.experiments.bsd_ec_benchmark import get_curve, matrix_det
    from reinmann.llm.base import Request as LlmReq
    from reinmann.llm.providers.fallback import FallbackModel, clear_slot_cooldowns

    c389 = get_curve("389a1")
    assert c389.gens == c389.generator_points()
    assert len(get_curve("11a1").gens) == 0
    c5077 = get_curve("5077a1")
    assert matrix_det(c5077.regulator_matrix(c5077.gens)) > 0.0

    calls = {"n": 0}

    class SharedSlowPrimary:
        model_id = "shared/slow-model"
        family = "shared_slow"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
            calls["n"] += 1
            raise TimeoutError("stream wall timeout (90s)")

    class FastSecondary:
        model_id = "fast/secondary-model"
        family = "fast_sec"

        def health(self) -> dict[str, Any]:
            return {"ok": True}

        def generate(self, req: LlmReq) -> tuple[Extracted, Usage]:
            return Extracted(ParseStatus.OK, raw="ok", cleaned="ok"), Usage(served_model=self.model_id)

    clear_slot_cooldowns()
    try:
        fb_math = FallbackModel(SharedSlowPrimary(), FastSecondary(), "shared-slow-slot", "fast-sec-slot")
        fb_eng = FallbackModel(SharedSlowPrimary(), FastSecondary(), "shared-slow-slot", "fast-sec-slot")
        ex1, _ = fb_math.generate(LlmReq(prompt="p1", num_predict=1024))
        ex2, _ = fb_eng.generate(LlmReq(prompt="p2", num_predict=1024))
        assert ex1.status == ParseStatus.OK
        assert ex2.status == ParseStatus.OK
        assert calls["n"] == 1
    finally:
        clear_slot_cooldowns()


def test_dual_worker_disjoint_focus_cross_process_lock_and_classical_dashboard_api(tmp_path: Path) -> None:
    import os
    from reinmann.experiments.bsd_proof_dag import BSDProofDAG
    from reinmann.verify.process_guard import cross_process_file_lock

    lock_file = tmp_path / "shared_test.lock"
    with cross_process_file_lock(lock_file, timeout_s=5.0):
        assert lock_file.exists()
        with cross_process_file_lock(lock_file, timeout_s=5.0):
            assert lock_file.exists()
        # Non-blocking OS lock probe while held must fail
        probe_fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR)
        try:
            with pytest.raises(OSError):
                if os.name == "nt":
                    import msvcrt
                    os.lseek(probe_fd, 0, os.SEEK_SET)
                    msvcrt.locking(probe_fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(probe_fd)
    # Re-acquiring immediately after release must succeed
    with cross_process_file_lock(lock_file, timeout_s=5.0):
        assert lock_file.exists()

    dag_path = tmp_path / "bsd_dag" / "goal_dag.json"
    dag1 = BSDProofDAG(dag_path)
    dag2 = BSDProofDAG(dag_path)

    hr_ids = {n.node_id for n in dag1.acquire_open_nodes(count=50, higher_rank_focus=True)}
    cls_ids = {n.node_id for n in dag2.acquire_open_nodes(count=50, classical_only=True)}
    assert len(cls_ids) >= 1
    assert len(hr_ids) >= 1
    assert (hr_ids & cls_ids) == set()

    cls_target = sorted(cls_ids)[0]
    hr_target = sorted(hr_ids)[0]
    dag1.note_failure(hr_target, "LEAN_COMPILE_ERROR")
    dag2.mark_closed(cls_target, "BSD.Verified.V_CLS_TEST", "BSD.Verified.V_CLS_TEST.thm")

    reloaded = BSDProofDAG(dag_path)
    assert reloaded.get_node(hr_target).attempts >= 1
    assert reloaded.get_node(cls_target).status == "CLOSED"

    ldir = _make_fake_lean_dir(tmp_path / "lean_dash")
    app = create_bsd_dashboard_app(
        lean_dir=ldir,
        reports_dir=tmp_path / "bsd_dag_dash",
        runner_dir=tmp_path / "bsd_runner",
        uploads_dir=tmp_path / "bsd_uploads",
    )
    client = TestClient(app)
    r_st = client.get("/api/state")
    assert r_st.status_code == 200
    body = r_st.json()
    assert "classical_runner" in body
    assert "latest_activity_classical" in body
    assert client.post("/api/classical_runner/stop").status_code == 200


def test_prune_reduction_preserves_shared_preexisting_dag_nodes(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_proof_dag import BSDProofDAG

    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    assert "SEED_MORDELL_WEIL_FINITE" in dag.nodes
    shared_type = dag.nodes["SEED_MORDELL_WEIL_FINITE"].lean_type
    parent_id = "ROOT_WEAK_BSD_DIRECT"
    assert parent_id in dag.nodes

    created = dag.mark_reduced(
        parent_id,
        reduction_theorem="BSD.Verified.TestMod.red",
        reduction_module="BSD.Verified.TestMod",
        subgoals=[
            {"id": "step_only_child", "title": "Owned child", "lean_type": "∀ x : ℕ, x = x"},
            {"id": "shared_mw", "title": "Shared MW", "lean_type": shared_type},
        ],
    )
    assert len(created) == 1
    owned_id = created[0].node_id
    assert "SEED_MORDELL_WEIL_FINITE" in dag.nodes[parent_id].child_ids

    removed = dag.prune_reduction(parent_id, reason="false split")
    assert removed == [owned_id]
    assert owned_id not in dag.nodes
    assert "SEED_MORDELL_WEIL_FINITE" in dag.nodes
    assert dag.nodes[parent_id].status == "OPEN"


def test_supervisor_prunes_false_reduction_and_preserves_shared_nodes(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_explorer import BSDResearchJournal
    from reinmann.experiments.bsd_proof_dag import BSDProofDAG
    from reinmann.experiments.bsd_supervisor import BSDSupervisorOperator

    reports_dir = tmp_path / "bsd_dag"
    dag = BSDProofDAG(reports_dir / "goal_dag.json")
    journal = BSDResearchJournal(reports_dir)

    shared_mw_type = dag.nodes["SEED_MORDELL_WEIL_RAT"].lean_type
    parent_id = "ROOT_WEAK_BSD_DIRECT"
    created = dag.mark_reduced(
        parent_id,
        reduction_theorem="BSD.Verified.FakeJet.red",
        reduction_module="BSD.Verified.FakeJet",
        subgoals=[
            {"id": "bad_jet", "title": "False CentralJet split", "lean_type": "∀ L : ℂ → ℂ, AnalyticAt ℂ L 1"},
            {"id": "shared_mw", "title": "Shared MW", "lean_type": shared_mw_type},
        ],
    )
    assert len(created) == 1
    bad_child_id = created[0].node_id
    dag.mark_closed("SEED_MORDELL_WEIL_RAT", "BSD.Verified.V_MW", "BSD.Verified.V_MW.mw")
    stuck_open = "SEED_HASSE_WEIL_RAT"

    class MockSupModel:
        model_id = "mock-supervisor"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            payload = {
                "health": "INTERVENTION_NEEDED",
                "summary": "Detected false AnalyticAt reduction and stuck leaf.",
                "actions": [
                    {
                        "action": "PRUNE_REDUCTION",
                        "node_id": parent_id,
                        "counterexample": "Function.update L 1 999 preserves HasMeromorphicContinuation but breaks AnalyticAt ℂ L 1",
                        "reason": "Owned child subgoal is provably false without local meromorphic equivalence L' =ᶠ[𝓝[≠] 1] L.",
                        "hint": "Use exists L', L' =ᶠ[𝓝[≠] 1] L ∧ AnalyticAt ℂ L' 1 instead of bare AnalyticAt.",
                    },
                    {
                        "action": "SET_HINT",
                        "node_id": stuck_open,
                        "reason": "Needs Mathlib 4.33.1 theorem name",
                        "hint": "Use Mathlib.Algebra.Polynomial and Rat.den_nz instead of deprecated lemmas.",
                    },
                    {
                        "action": "PRUNE_REDUCTION",
                        "node_id": "ROOT_WEAK_BSD",
                        "counterexample": "attempted root prune",
                        "reason": "should be blocked by Python guardrail",
                    },
                ],
            }
            raw = "```json\n" + json.dumps(payload) + "\n```"
            return Extracted(ParseStatus.OK, raw=raw, cleaned=raw), Usage(served_model="mock-supervisor")

    sup = BSDSupervisorOperator(dag, journal, reports_dir)
    rep = sup.audit_once(MockSupModel(), dry_run=False, trigger="test")

    assert rep["health"] == "INTERVENTION_NEEDED"
    applied = {(a["action"], a["node_id"]) for a in rep["applied_actions"]}
    rejected = {(r["action"], r["node_id"], r["guard_reason"]) for r in rep["rejected_actions"]}
    assert ("PRUNE_REDUCTION", parent_id) in applied
    assert ("SET_HINT", stuck_open) in applied
    assert ("PRUNE_REDUCTION", "ROOT_WEAK_BSD", "PROTECTED_ROOT") in rejected

    reloaded = BSDProofDAG(reports_dir / "goal_dag.json")
    assert bad_child_id not in reloaded.nodes
    assert reloaded.nodes["SEED_MORDELL_WEIL_RAT"].status == "CLOSED"
    assert reloaded.nodes[parent_id].status == "OPEN"
    assert "AnalyticAt" in reloaded.nodes[parent_id].human_hint
    assert "Mathlib.Algebra.Polynomial" in reloaded.nodes[stuck_open].human_hint
    assert sup.log_path.exists()
    assert len(sup.load_history()) == 1


def test_supervisor_guardrails_block_owned_closed_and_empty_reason(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_explorer import BSDResearchJournal
    from reinmann.experiments.bsd_proof_dag import BSDProofDAG
    from reinmann.experiments.bsd_supervisor import BSDSupervisorOperator

    reports_dir = tmp_path / "bsd_dag"
    dag = BSDProofDAG(reports_dir / "goal_dag.json")
    journal = BSDResearchJournal(reports_dir)

    p1 = "ROOT_WEAK_BSD_DIRECT"
    c1 = dag.mark_reduced(
        p1,
        reduction_theorem="BSD.Verified.Good.red",
        reduction_module="BSD.Verified.Good",
        subgoals=[{"id": "owned_done", "title": "Done child", "lean_type": "∀ k : ℕ, k + 0 = k"}],
    )
    assert len(c1) == 1
    dag.mark_closed(c1[0].node_id, "BSD.Verified.OwnedDone", "BSD.Verified.OwnedDone.ok")

    p2 = "SEED_HASSE_WEIL_RAT"
    c2 = dag.mark_reduced(
        p2,
        reduction_theorem="BSD.Verified.Other.red",
        reduction_module="BSD.Verified.Other",
        subgoals=[{"id": "open_kid", "title": "Open kid", "lean_type": "∀ z : ℤ, z = z"}],
    )
    assert len(c2) == 1

    class BlockTestModel:
        model_id = "mock-guard"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            payload = {
                "health": "INTERVENTION_NEEDED",
                "summary": "Check guardrails",
                "actions": [
                    {
                        "action": "PRUNE_REDUCTION",
                        "node_id": p1,
                        "counterexample": "valid counterexample text here",
                        "reason": "valid reason text here",
                    },
                    {
                        "action": "PRUNE_REDUCTION",
                        "node_id": p2,
                        "counterexample": "",
                        "reason": "short",
                    },
                ],
            }
            raw = json.dumps(payload)
            return Extracted(ParseStatus.OK, raw=raw, cleaned=raw), Usage(served_model="mock-guard")

    sup = BSDSupervisorOperator(dag, journal, reports_dir)
    rep = sup.audit_once(BlockTestModel(), dry_run=False, trigger="test")
    rej = {(r["node_id"], r["guard_reason"]) for r in rep["rejected_actions"]}
    assert (p1, "HAS_OWNED_CLOSED_DESCENDANT") in rej
    assert (p2, "INSUFFICIENT_JUSTIFICATION") in rej
    assert dag.get_node(p1).status == "REDUCED"
    assert dag.get_node(p2).status == "REDUCED"


def test_dashboard_supervisor_endpoint_and_state(tmp_path: Path) -> None:
    ldir = _make_fake_lean_dir(tmp_path / "lean_sup")
    app = create_bsd_dashboard_app(
        lean_dir=ldir,
        reports_dir=tmp_path / "bsd_dag_sup",
        runner_dir=tmp_path / "bsd_runner_sup",
        uploads_dir=tmp_path / "bsd_uploads_sup",
    )
    client = TestClient(app)
    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    st = r_state.json()
    assert "supervisor" in st
    assert "running" in st["supervisor"]
    assert "enabled" in st["supervisor"]

    r_sup = client.get("/api/supervisor")
    assert r_sup.status_code == 200
    sup_body = r_sup.json()
    assert "history" in sup_body
    assert "health" in sup_body


# ---------------------------------------------------------------------------
# Faz 1 — Weak BSD kapsam seçicisi + tekrar sınırı (WEAK_BSD_PLAN.md)
# ---------------------------------------------------------------------------
def _legacy_candidate_ids(
    dag: BSDProofDAG,
    *,
    higher_rank_focus: bool = False,
    classical_only: bool = False,
) -> list[str]:
    """`1f9033c` baseline seçicisinin ADAY FİLTRESİ (sıralama hariç) — eski/yeni karşılaştırması için."""
    from reinmann.experiments.bsd_proof_dag import _is_classical_known_node

    opens = [n for n in dag.nodes.values() if n.status == "OPEN"]
    if classical_only:
        return [n.node_id for n in opens if _is_classical_known_node(n)]
    non_strong = [n for n in opens if n.node_id != "ROOT_STRONG_BSD" or n.pinned]
    if non_strong:
        opens = non_strong
    if higher_rank_focus:
        non_classical = [n for n in opens if (not _is_classical_known_node(n)) or n.pinned]
        if non_classical:
            opens = non_classical
    return [n.node_id for n in opens]


def _seed_statement(node_id: str) -> str:
    """Tohum DAG'ındaki düğümün güncel hedef ifadesi (imza varsayılanı bunu kullanır)."""
    from reinmann.experiments.bsd_proof_dag import _default_nodes

    for node in _default_nodes():
        if node.node_id == node_id:
            return node.lean_type
    return "∀ (E : WeierstrassCurve.Affine ℚ) [E.IsElliptic], True"


def _attempt_entry(
    attempt_id: str,
    node_id: str,
    *,
    body: str = "theorem t : True := trivial",
    mode: str = "DIRECT_CLOSE",
    method_basis: str = "normalized_proof_body",
    statement: str | None = None,
    error: str = "unknown identifier 'bsd_weak_rank_eq'",
    error_count: int | None = 4,
    worker_focus: str = "all",
    verified_modules: list[str] | None = None,
    is_full_attempt: bool = True,
    non_mathematical_reason: str = "",
    final_stage: str = "GATE_3_LAKE_BUILD",
) -> dict[str, Any]:
    """Faz 1.1 imza biçimi: `mode` gönderim biçimidir, `method` gönderilen ispat gövdesinin parmak izidir."""
    from reinmann.experiments.bsd_proof_dag import proof_body_fingerprint, statement_digest

    if statement is None:
        statement = _seed_statement(node_id)
    method = proof_body_fingerprint(body) if method_basis else ""
    return {
        "attempt_id": attempt_id,
        "node_id": node_id,
        "accepted": False,
        "repeat_signature": {
            "node_id": node_id,
            "mode": mode,
            "method": method,
            "method_basis": method_basis,
            "statement_summary": statement[:200],
            "statement_digest": statement_digest(statement),
            "final_stage": final_stage,
            "essential_error": error,
            "error_count": error_count,
            "is_full_attempt": bool(is_full_attempt and method and method_basis),
            "non_mathematical_reason": non_mathematical_reason,
            "worker_focus": worker_focus,
            "verified_modules": [] if verified_modules is None else verified_modules,
        },
    }


def test_phase1_weak_worker_never_selects_pinned_strong_only_target(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    for nid in list(dag.node_order):
        if nid != "ROOT_STRONG_BSD" and dag.nodes[nid].status == "OPEN":
            dag.mark_closed(nid, "BSD.Verified.V_TEST", "t")
    dag.pin_node("ROOT_STRONG_BSD", True)

    sel = dag.select_targets(count=1, weak_bsd_only=True)
    assert sel["nodes"] == []
    assert sel["report"]["status"] == "NO_ELIGIBLE_TARGET"
    assert sel["report"]["excluded"]["ROOT_STRONG_BSD"]["reason"] == "strong-only"
    # Kök kapanışı DEĞİL: hedef hâlâ açık, başarı bildirilmiyor.
    assert dag.nodes["ROOT_STRONG_BSD"].status == "OPEN"
    assert dag.acquire_open_nodes(1) == []


def test_phase1_both_weak_root_leaves_reachable_shared_leaf_once_and_reduction_keeps_root_open(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    shared_type = dag.nodes["SEED_WEAK_BSD_GIVEN_CONT"].lean_type

    created = dag.mark_reduced(
        "ROOT_WEAK_BSD_DIRECT",
        reduction_theorem="BSD.Core.weak_of_continuation",
        reduction_module="BSD.Core",
        subgoals=[{"id": "S1", "title": "Shared continuation leaf", "lean_type": shared_type}],
    )
    assert created == []  # aynı ifade mevcut düğüme bağlandı (ortak yaprak)

    scope = dag.weak_scope()
    assert set(scope["roots"]) == {"ROOT_WEAK_BSD", "ROOT_WEAK_BSD_DIRECT"}
    shared = scope["candidates"]["SEED_WEAK_BSD_GIVEN_CONT"]
    assert shared["shared"] is True
    assert "SEED_WEAK_BSD_GIVEN_CONT" in shared["path"]
    assert list(scope["candidates"]).count("SEED_WEAK_BSD_GIVEN_CONT") == 1

    # İndirgeme kabulü kökü kapatmaz.
    assert dag.nodes["ROOT_WEAK_BSD_DIRECT"].status == "REDUCED"
    sel = dag.select_targets(count=10, weak_bsd_only=True)
    assert "SEED_WEAK_BSD_GIVEN_CONT" in sel["report"]["eligible"]
    assert "SEED_HASSE_WEIL_RAT" in sel["report"]["eligible"]


def test_phase1_support_role_unknown_linkage_and_worker_separation(tmp_path: Path) -> None:
    from reinmann.experiments.bsd_proof_dag import BsdNode

    dag = BSDProofDAG(tmp_path / "dag.json")
    scope = dag.weak_scope()
    mw = scope["candidates"]["SEED_MORDELL_WEIL_RAT"]
    assert mw["via"] == "support"
    assert mw["serves"] == "ROOT_WEAK_BSD"
    assert "finrank" in mw["support_reason"]
    assert scope["excluded"]["SEED_MORDELL_WEIL_FINITE"]["reason"] == "strong-only"

    dag.nodes["UNRELATED_TARGET"] = BsdNode(
        node_id="UNRELATED_TARGET",
        title="Unrelated target",
        lean_type="True",
        status="OPEN",
        depth=1,
    )
    dag.node_order.append("UNRELATED_TARGET")
    dag.save()

    sel = dag.select_targets(count=10, weak_bsd_only=True)
    assert "UNRELATED_TARGET" not in sel["report"]["eligible"]
    assert sel["report"]["excluded"]["UNRELATED_TARGET"]["reason"] == "unknown-linkage"
    assert "UNRELATED_TARGET" in dag.nodes  # silinmedi, yalnızca seçim dışı

    cls = dag.select_targets(count=10, weak_bsd_only=True, classical_only=True, worker_focus="classical")
    assert set(cls["report"]["eligible"]) == {"SEED_HASSE_WEIL_RAT", "SEED_MORDELL_WEIL_RAT"}

    hr = dag.select_targets(count=10, weak_bsd_only=True, higher_rank_focus=True, worker_focus="higher_rank")
    assert "SEED_HASSE_WEIL_RAT" not in hr["report"]["eligible"]
    assert "SEED_MORDELL_WEIL_RAT" not in hr["report"]["eligible"]

    # Yalnızca klasik hedef kalırsa yüksek rank işçisi klasik görev ALMAZ (eski kod düşüyordu).
    dag.mark_closed("SEED_WEAK_BSD_GIVEN_CONT", "BSD.Verified.V_TEST", "t")
    dag.mark_closed("ROOT_WEAK_BSD_DIRECT", "BSD.Verified.V_TEST", "t")
    hr2 = dag.select_targets(count=1, weak_bsd_only=True, higher_rank_focus=True, worker_focus="higher_rank")
    assert hr2["nodes"] == []
    assert hr2["report"]["status"] == "NO_ELIGIBLE_TARGET"


def test_phase1_repeat_limit_defers_other_leaf_and_never_blocks_single_leaf(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    dag.pin_node("SEED_HASSE_WEIL_RAT", True)
    history = [_attempt_entry(f"PREV_{i}", "SEED_HASSE_WEIL_RAT", error_count=4) for i in range(3)]

    sel = dag.select_targets(
        count=1, weak_bsd_only=True, attempt_history=history, worker_focus="all", verified_modules=[]
    )
    assert sel["nodes"][0].node_id != "SEED_HASSE_WEIL_RAT"
    assert [d["node_id"] for d in sel["report"]["deferred_repeat"]] == ["SEED_HASSE_WEIL_RAT"]

    # Tek uygun yaprak varsa düğüm engellenmez/kapatılmaz; gerekçe tekrar kısıtını taşır.
    for nid in ("SEED_WEAK_BSD_GIVEN_CONT", "ROOT_WEAK_BSD_DIRECT", "SEED_MORDELL_WEIL_RAT"):
        dag.mark_closed(nid, "BSD.Verified.V_TEST", "t")
    sel2 = dag.select_targets(
        count=1, weak_bsd_only=True, attempt_history=history, worker_focus="all", verified_modules=[]
    )
    assert sel2["nodes"][0].node_id == "SEED_HASSE_WEIL_RAT"
    assert sel2["report"]["deferred_repeat"] == []
    assert "tekrar kısıtı" in sel2["report"]["rationale"]["SEED_HASSE_WEIL_RAT"]
    assert dag.nodes["SEED_HASSE_WEIL_RAT"].status == "OPEN"


def test_phase1_repeat_limit_reaches_model_prompt_and_journal_signature(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")
    for i in range(3):
        journal.record_attempt(_attempt_entry(f"PREV_{i}", "SEED_HASSE_WEIL_RAT", error_count=4))

    prompts: list[str] = []

    class Model:
        model_id = "fake-primary"
        family = "test"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            prompts.append(req.prompt)
            txt = (
                "[IDEA]: Try a different route.\n"
                "[MODE]: DIRECT_CLOSE\n"
                "```lean\nimport Statement\nnamespace BSD.Verified.Mock\n"
                "theorem t : True := trivial\nend BSD.Verified.Mock\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(
                prompt_tokens=10, completion_tokens=10, served_model="fake-primary"
            )

    class Wall:
        def build_context_summary(self) -> str:
            return "=== MOCK CONTEXT ==="

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def verified_modules(self) -> list[str]:
            return []

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail="BSD/Cand.lean:12:4: error: unknown identifier 'bsd_weak_rank_eq'",
            )

    explorer = BSDZeroEscapeExplorer(Wall(), dag, journal, knowledge)  # type: ignore[arg-type]
    explorer.run_node_attempt(
        Model(),
        attempt_id="NEW_1",
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=1,
        worker_focus="all",
    )

    assert prompts, "model çağrısı yapılmadı"
    assert "REPEAT LIMIT ACTIVE" in prompts[0]
    assert "PREV_0, PREV_1, PREV_2" in prompts[0]
    assert "unknown identifier 'bsd_weak_rank_eq'" in prompts[0]
    assert "DIRECT_CLOSE" in prompts[0]
    assert "MUST change the method" in prompts[0]

    entry = journal.load_attempts(limit=0)[-1]
    sig = entry["repeat_signature"]
    assert sig["is_full_attempt"] is True
    assert sig["mode"] == "DIRECT_CLOSE"
    assert sig["method_basis"] == "normalized_proof_body"
    assert sig["method"] and sig["method"] != "DIRECT_CLOSE"
    assert sig["statement_digest"]
    assert sig["final_stage"] == "GATE_3_LAKE_BUILD"
    assert sig["essential_error"] == "unknown identifier 'bsd_weak_rank_eq'"
    assert sig["error_count"] == 1
    assert entry["repeat_limit_active"] is True


def test_phase1_repeat_limit_has_no_false_blocking(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    err = "unknown identifier 'bsd_weak_rank_eq'"

    decreasing = [_attempt_entry(f"D{i}", nid, error_count=c) for i, c in enumerate((5, 4, 3))]
    assert dag.compute_repeat_constraints(decreasing, worker_focus="all", verified_modules=[]) == {}

    different_lemma = [
        _attempt_entry("L0", nid, error=err),
        _attempt_entry("L1", nid, error="unknown identifier 'hasse_weil_continuation'"),
        _attempt_entry("L2", nid, error=err),
    ]
    assert dag.compute_repeat_constraints(different_lemma, worker_focus="all", verified_modules=[]) == {}

    network = [
        _attempt_entry(
            f"N{i}",
            nid,
            error="",
            error_count=None,
            is_full_attempt=False,
            non_mathematical_reason="NO_WALL_SUBMISSION",
        )
        for i in range(3)
    ]
    assert dag.compute_repeat_constraints(network, worker_focus="all", verified_modules=[]) == {}

    legacy = [{"attempt_id": f"O{i}", "node_id": nid, "accepted": False} for i in range(5)]
    assert dag.compute_repeat_constraints(legacy, worker_focus="all", verified_modules=[]) == {}

    streak = [_attempt_entry(f"S{i}", nid, error_count=4) for i in range(3)]
    # Doğrulanmış modül bilgisi bilinmiyorsa yanlış engelleme yapılmaz.
    assert dag.compute_repeat_constraints(streak, worker_focus="all", verified_modules=None) == {}
    # Farklı işçi odaklı kayıtlar başka işçiyi bağlamaz.
    assert dag.compute_repeat_constraints(streak, worker_focus="higher_rank", verified_modules=[]) == {}
    assert nid in dag.compute_repeat_constraints(streak, worker_focus="all", verified_modules=[])
    # İlgili yeni doğrulanmış lemma gelirse kısıt kalkar.
    relevant_module = dag.nodes["ROOT_WEAK_BSD"].reduction_module
    assert relevant_module
    assert dag.compute_repeat_constraints(streak, worker_focus="all", verified_modules=[relevant_module]) == {}


def test_phase1_repeat_state_survives_restart(tmp_path: Path) -> None:
    dag_path = tmp_path / "goal_dag.json"
    dag = BSDProofDAG(dag_path)
    journal = BSDResearchJournal(tmp_path)
    for i in range(3):
        journal.record_attempt(_attempt_entry(f"R{i}", "SEED_HASSE_WEIL_RAT", error_count=4))

    before = dag.compute_repeat_constraints(
        journal.load_attempts(limit=0), worker_focus="all", verified_modules=[]
    )
    assert "SEED_HASSE_WEIL_RAT" in before

    dag2 = BSDProofDAG(dag_path)
    journal2 = BSDResearchJournal(tmp_path)
    after = dag2.compute_repeat_constraints(
        journal2.load_attempts(limit=0), worker_focus="all", verified_modules=[]
    )
    assert after == before


def test_phase1_candidate_comparison_on_temp_copy_of_live_dag(tmp_path: Path) -> None:
    import hashlib
    import shutil

    live = Path(__file__).resolve().parents[1] / "reports" / "bsd_dag" / "goal_dag.json"
    if not live.exists():
        pytest.skip("canlı DAG dosyası yok")
    before = hashlib.sha256(live.read_bytes()).hexdigest()

    copy_path = tmp_path / "goal_dag.json"
    shutil.copy2(live, copy_path)
    dag = BSDProofDAG(copy_path)

    scope = dag.weak_scope()
    opens = {n.node_id for n in dag.nodes.values() if n.status == "OPEN"}
    assert opens == set(scope["candidates"]) | set(scope["excluded"])

    for label, kwargs in (
        ("ALL_WEAK", {}),
        ("RANK>=2", {"higher_rank_focus": True}),
        ("CLASSICAL", {"classical_only": True}),
    ):
        old = _legacy_candidate_ids(dag, **kwargs)
        new = dag.select_targets(count=len(opens), weak_bsd_only=True, **kwargs)["report"]["eligible"]
        print(f"[{label}] eski={sorted(old)}")
        print(f"[{label}] yeni={sorted(new)}")
        print(f"[{label}] dislanan={ {k: v['reason'] for k, v in scope['excluded'].items()} }")
        assert set(new) <= set(scope["candidates"])
        assert "ROOT_STRONG_BSD" not in new

    after = hashlib.sha256(live.read_bytes()).hexdigest()
    assert before == after  # canlı DAG'a yazılmadı


# ---------------------------------------------------------------------------
# Faz 1.1 — yöntem kanıtı, ilk tanı gövdesi, seri mantığı, işçi ayrımı
# ---------------------------------------------------------------------------
def _faz11_diag(line: int, given: str, expected: str, path: str = "C:\\tmp\\Cand.lean") -> str:
    return (
        f"{path}:{line}:2: error: Type mismatch\n"
        "  foo\n"
        "has type\n"
        f"  {given}\n"
        "but is expected to have type\n"
        f"  {expected}\n"
    )


def test_faz11_essential_error_uses_first_diagnostic_body_and_keeps_types() -> None:
    from reinmann.experiments.bsd_proof_dag import normalize_first_lean_error

    diag = _faz11_diag(44, "ℕ", "ℤ") + "C:\\tmp\\Cand.lean:90:1: error: unsolved goals\n  goal\n"
    out = normalize_first_lean_error(diag)
    assert "ℕ" in out and "ℤ" in out
    assert "unsolved goals" not in out  # sonraki tanıya geçilmez
    assert "Cand.lean" not in out
    assert ":44:2" not in out


def test_faz11_same_header_different_types_do_not_match_and_same_types_elsewhere_match() -> None:
    from reinmann.experiments.bsd_proof_dag import normalize_first_lean_error

    a = normalize_first_lean_error(_faz11_diag(44, "ℕ", "ℤ"))
    b = normalize_first_lean_error(_faz11_diag(44, "ℚ", "ℤ"))
    c = normalize_first_lean_error(_faz11_diag(7, "ℕ", "ℤ", path="D:\\other\\Cand2.lean"))
    assert a and b
    assert a != b
    assert a == c


def test_faz11_bare_type_mismatch_header_is_not_enough_information() -> None:
    from reinmann.experiments.bsd_proof_dag import normalize_first_lean_error

    assert normalize_first_lean_error("Cand.lean:1:1: error: Type mismatch\n") == ""
    assert normalize_first_lean_error("Cand.lean:1:1: error: Type mismatch\n\n") == ""


def test_faz11_same_mode_and_error_with_different_proof_bodies_do_not_constrain(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    hist = [
        _attempt_entry("A0", nid, body="theorem t : True := trivial"),
        _attempt_entry("A1", nid, body="theorem t : True := by decide"),
        _attempt_entry("A2", nid, body="theorem t : True := by simp"),
    ]
    assert {e["repeat_signature"]["mode"] for e in hist} == {"DIRECT_CLOSE"}
    assert dag.compute_repeat_constraints(hist, worker_focus="all", verified_modules=[]) == {}


def test_faz11_identical_proof_body_three_times_constrains(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    hist = [_attempt_entry(f"A{i}", nid, body="theorem t : True := trivial") for i in range(3)]
    assert nid in dag.compute_repeat_constraints(hist, worker_focus="all", verified_modules=[])


def test_faz11_legacy_mode_only_signatures_are_not_method_evidence(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    legacy = []
    for i in range(3):
        entry = _attempt_entry(f"L{i}", nid)
        entry["repeat_signature"]["method"] = "DIRECT_CLOSE"  # yalnız mod
        entry["repeat_signature"]["method_basis"] = ""
        legacy.append(entry)
    assert dag.compute_repeat_constraints(legacy, worker_focus="all", verified_modules=[]) == {}


def test_faz11_improvement_restarts_the_series(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    for counts, expect in (((3, 2, 3), False), ((2, 4, 3), False), ((2, 2, 2), True)):
        hist = [_attempt_entry(f"S{i}", nid, error_count=c) for i, c in enumerate(counts)]
        cons = dag.compute_repeat_constraints(hist, worker_focus="all", verified_modules=[])
        assert (nid in cons) is expect, counts


def test_faz11_statement_change_invalidates_old_series(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    s1 = dag.nodes[nid].lean_type
    s2 = f"{s1} ∧ True"
    changed = [
        _attempt_entry("A0", nid, statement=s1),
        _attempt_entry("A1", nid, statement=s2),
        _attempt_entry("A2", nid, statement=s2),
    ]
    assert dag.compute_repeat_constraints(changed, worker_focus="all", verified_modules=[]) == {}
    same = [_attempt_entry(f"B{i}", nid, statement=s1) for i in range(3)]
    assert nid in dag.compute_repeat_constraints(same, worker_focus="all", verified_modules=[])


def test_faz11_missing_method_attempt_does_not_merge_two_series(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"
    without_method = _attempt_entry("MID", nid, method_basis="")
    without_method["repeat_signature"]["is_full_attempt"] = False
    hist = [
        _attempt_entry("A0", nid),
        _attempt_entry("A1", nid),
        without_method,
        _attempt_entry("B0", nid),
        _attempt_entry("B1", nid),
    ]
    assert dag.compute_repeat_constraints(hist, worker_focus="all", verified_modules=[]) == {}


def test_faz11_provider_error_is_not_a_mathematical_attempt(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    nid = "SEED_HASSE_WEIL_RAT"

    provider_sig = _attempt_entry("P0", nid, is_full_attempt=False, non_mathematical_reason="PROVIDER_ERROR")
    hist = [
        _attempt_entry("A0", nid),
        provider_sig,
        _attempt_entry("A1", nid),
        _attempt_entry("A2", nid),
    ]
    assert nid in dag.compute_repeat_constraints(hist, worker_focus="all", verified_modules=[])

    only_provider = [
        {"attempt_id": f"Q{i}", "node_id": nid, "accepted": False, "rejection_code": "PROVIDER_ERROR"}
        for i in range(4)
    ]
    assert dag.compute_repeat_constraints(only_provider, worker_focus="all", verified_modules=[]) == {}


def test_faz11_pinned_classical_target_is_not_offered_to_higher_rank_worker(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    for nid in ("SEED_WEAK_BSD_GIVEN_CONT", "ROOT_WEAK_BSD_DIRECT"):
        dag.mark_closed(nid, "BSD.Verified.V_TEST", "t")
    dag.pin_node("SEED_HASSE_WEIL_RAT", True)

    hr = dag.select_targets(count=1, weak_bsd_only=True, higher_rank_focus=True)
    assert hr["nodes"] == []
    assert hr["report"]["status"] == "NO_ELIGIBLE_TARGET"
    assert hr["report"]["excluded"]["SEED_HASSE_WEIL_RAT"]["reason"] == "classical-node"

    cls = dag.select_targets(count=1, weak_bsd_only=True, classical_only=True)
    assert cls["nodes"][0].node_id == "SEED_HASSE_WEIL_RAT"


def test_faz11_worker_candidate_sets_are_disjoint(tmp_path: Path) -> None:
    dag = BSDProofDAG(tmp_path / "dag.json")
    hr = set(dag.select_targets(count=50, weak_bsd_only=True, higher_rank_focus=True)["report"]["eligible"])
    cls = set(dag.select_targets(count=50, weak_bsd_only=True, classical_only=True)["report"]["eligible"])
    assert hr and cls
    assert hr & cls == set()


def test_faz11_real_runner_chain_repeat_prompt_and_no_false_deferral(tmp_path: Path) -> None:
    import importlib.util

    ams_root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "run_bsd_research_faz11", ams_root / "scripts" / "run_bsd_research.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    from reinmann.experiments.bsd_literature_scout import BSDLiteratureScout

    diag = _faz11_diag(12, "ℕ", "ℤ")

    class OfflineScout(BSDLiteratureScout):
        """Ağ çağrısı yapmaz; gerçek sınıfın geri kalanı aynen çalışır."""

        def _http_get_text(self, url: str) -> str:
            raise RuntimeError("offline test")

    class FakeWall:
        def __init__(self, lean_dir: Path | None = None, reports_dir: Path | None = None) -> None:
            self.lean_dir = lean_dir
            self.reports_dir = reports_dir

        def purge_sanity_test_artifacts(self) -> list[str]:
            return []

        def ensure_initialized(self) -> None:
            return None

        def verified_modules(self) -> list[str]:
            return []

        def existing_verified_namespaces(self) -> set[str]:
            return set()

        def build_context_summary(self) -> str:
            return "=== MOCK CONTEXT ==="

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail=diag,
            )

        def submit_dag_verified_reduction(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail=diag,
            )

    mod.BSDKernelSubmissionWall = FakeWall  # type: ignore[assignment]
    mod.BSDLiteratureScout = OfflineScout  # type: ignore[assignment]

    def _make_model(body_for_prompt: Any) -> Any:
        class FakeModel:
            model_id = "fake-faz11"
            family = "test"

            def __init__(self) -> None:
                self.prompts: list[str] = []
                self.namespaces: list[str] = []

            def generate(self, req: Any) -> tuple[Extracted, Usage]:
                self.prompts.append(req.prompt)
                # Faz 1.2: model her dalgada promptta istenen (her denemede değişen) ad alanını kullanır.
                blob = f"{getattr(req, 'system', '') or ''}\n{req.prompt}"
                m = re.search(r"namespace\s+(BSD\.Verified\.[A-Za-z0-9_]+)", blob)
                ns = m.group(1) if m else "BSD.Verified.Mock"
                self.namespaces.append(ns)
                body = body_for_prompt(req.prompt)
                txt = (
                    "[IDEA]: deneme\n"
                    "[MODE]: DIRECT_CLOSE\n"
                    "```lean\nimport Statement\n"
                    f"namespace {ns}\n{body}\nend {ns}\n```"
                )
                return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(
                    prompt_tokens=10, completion_tokens=10, served_model="fake-faz11"
                )

        return FakeModel()

    def _run(name: str, *, body_for_prompt: Any, waves: int, close_nodes: tuple[str, ...] = (), pin: str = "") -> Any:
        base = tmp_path / name
        reports = base / "reports"
        runner = base / "runner"
        uploads = base / "uploads"
        lean = base / "lean"
        (lean / "BSD" / "Verified").mkdir(parents=True, exist_ok=True)
        (lean / "BSD" / "Candidates").mkdir(parents=True, exist_ok=True)
        reports.mkdir(parents=True, exist_ok=True)
        (reports / "runner_config.json").write_text(
            json.dumps({"wave_pause_s": 0, "max_turns": 1, "higher_rank_focus": False}), encoding="utf-8"
        )
        dag = BSDProofDAG(reports / "goal_dag.json")
        for nid in close_nodes:
            dag.mark_closed(nid, "BSD.Verified.V_TEST", "t")
        if pin:
            dag.pin_node(pin, True)
        model = _make_model(body_for_prompt)
        out = mod.run_bsd_research_loop(
            max_waves=waves,
            lean_dir=lean,
            reports_dir=reports,
            runner_dir=runner,
            uploads_dir=uploads,
            model_override=model,
            repair_model_override=model,
            referee_model_override=model,
            max_turns_override=1,
            focus_mode="classical",
        )
        entries = BSDResearchJournal(reports).load_attempts(limit=0)
        return out, entries, model.prompts, model.namespaces

    # (1) Aynı gövde üç kez → dördüncü dalgada alternatif yaprak seçilir.
    _out_a, entries_a, _prompts_a, namespaces_a = _run(
        "same_body",
        body_for_prompt=lambda _p: "theorem t : True := trivial",
        waves=4,
        pin="SEED_HASSE_WEIL_RAT",
    )
    ids_a = [e["node_id"] for e in entries_a]
    assert len(entries_a) == 4, ids_a
    # Model her dalgada promptta istenen, her denemede değişen ad alanını gerçekten kullandı.
    assert all(ns.startswith("BSD.Verified.Attempt_") for ns in namespaces_a), namespaces_a
    assert len(set(namespaces_a)) >= 3, namespaces_a
    assert ids_a[:3] == ["SEED_HASSE_WEIL_RAT"] * 3
    assert ids_a[3] != "SEED_HASSE_WEIL_RAT"
    assert all(e["repeat_signature"]["method_basis"] == "normalized_proof_body" for e in entries_a)
    assert all(e["repeat_signature"]["mode"] == "DIRECT_CLOSE" for e in entries_a)
    # Aynı ispat gövdesi, farklı sistem ad alanlarına rağmen aynı yöntem özetini verir.
    assert len({e["repeat_signature"]["method"] for e in entries_a[:3]}) == 1

    # (2) Tek hedef → hedef seçilmeye devam eder, sonraki prompt değişir.
    _out_b, entries_b, prompts_b, _namespaces_b = _run(
        "single_leaf",
        body_for_prompt=lambda _p: "theorem t : True := trivial",
        waves=4,
        close_nodes=("SEED_MORDELL_WEIL_RAT",),
        pin="SEED_HASSE_WEIL_RAT",
    )
    assert [e["node_id"] for e in entries_b] == ["SEED_HASSE_WEIL_RAT"] * 4
    assert entries_b[0]["repeat_limit_active"] is False
    assert entries_b[3]["repeat_limit_active"] is True
    assert "REPEAT LIMIT ACTIVE" not in prompts_b[0]
    assert "REPEAT LIMIT ACTIVE" in prompts_b[-1]

    # (3) Farklı ispat gövdeleri → yanlış erteleme yok.
    distinct_bodies = [
        "theorem t : True := trivial",
        "theorem t : True := by decide",
        "theorem t : True := by simp",
        "theorem t : True := by omega",
        "theorem t : True := by exact trivial",
    ]
    call_counter = {"n": 0}

    def _next_distinct_body(_p: Any) -> str:
        body = distinct_bodies[call_counter["n"] % len(distinct_bodies)]
        call_counter["n"] += 1
        return body

    _out_c, entries_c, _prompts_c, _namespaces_c = _run(
        "different_bodies",
        body_for_prompt=_next_distinct_body,
        waves=4,
        pin="SEED_HASSE_WEIL_RAT",
    )
    assert [e["node_id"] for e in entries_c] == ["SEED_HASSE_WEIL_RAT"] * 4
    assert all(e["repeat_limit_active"] is False for e in entries_c)


def test_faz12_proof_body_fingerprint_ignores_system_namespace_and_attempt_id() -> None:
    from reinmann.experiments.bsd_proof_dag import proof_body_fingerprint

    ns1, aid1 = "BSD.Verified.Attempt_BSD_W0001_A00001", "BSD_W0001_A00001"
    ns2, aid2 = "BSD.Verified.Attempt_BSD_W0002_A00002", "BSD_W0002_A00002"

    def _fp(code: str, ns: str, aid: str) -> str:
        return proof_body_fingerprint(code, attempt_namespace=ns, attempt_id=aid)

    same1 = f"import Statement\nnamespace {ns1}\ntheorem t : True := trivial\nend {ns1}\n"
    same2 = f"import Statement\nnamespace {ns2}\ntheorem t : True := trivial\nend {ns2}\n"
    assert _fp(same1, ns1, aid1)
    assert _fp(same1, ns1, aid1) == _fp(same2, ns2, aid2)

    # Farklı ispat içeriği → farklı özet.
    different_body = f"import Statement\nnamespace {ns1}\ntheorem t : True := by decide\nend {ns1}\n"
    assert _fp(different_body, ns1, aid1) != _fp(same1, ns1, aid1)

    # Gerçek lemma referansları ve hipotezler korunur.
    ref_a = (
        f"namespace {ns1}\ntheorem t (h : HasseWeil.HasMeromorphicContinuation E L) "
        f": True := h.elim\nend {ns1}\n"
    )
    ref_b = (
        f"namespace {ns1}\ntheorem t (h : HasseWeil.HasAnalyticContinuation E L) "
        f": True := h.elim\nend {ns1}\n"
    )
    assert _fp(ref_a, ns1, aid1) != _fp(ref_b, ns1, aid1)

    # Deneme kimliğini taşıyan geçici ana teorem adı kararlılaşır.
    tmp_a = f"namespace {ns1}\ntheorem main_{aid1} : True := trivial\nend {ns1}\n"
    tmp_b = f"namespace {ns2}\ntheorem main_{aid2} : True := trivial\nend {ns2}\n"
    assert _fp(tmp_a, ns1, aid1) == _fp(tmp_b, ns2, aid2)

    # Sistem tarafından üretilmeyen ad alanı ve teorem adı eşitlik sayılmaz.
    other_a = "import Statement\nnamespace BSD.Verified.Mock\ntheorem alpha : True := trivial\nend BSD.Verified.Mock\n"
    other_b = "import Statement\nnamespace BSD.Verified.Other\ntheorem beta : True := trivial\nend BSD.Verified.Other\n"
    assert _fp(other_a, ns1, aid1) != _fp(other_b, ns1, aid1)


def test_faz12_statement_change_drops_old_constraint_without_new_attempt(tmp_path: Path) -> None:
    nid = "SEED_HASSE_WEIL_RAT"

    class Model:
        model_id = "fake-faz12"
        family = "test"

        def __init__(self) -> None:
            self.prompts: list[str] = []

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            self.prompts.append(req.prompt)
            txt = (
                "[IDEA]: deneme\n"
                "[MODE]: DIRECT_CLOSE\n"
                "```lean\nimport Statement\nnamespace BSD.Verified.Mock\n"
                "theorem t : True := trivial\nend BSD.Verified.Mock\n```"
            )
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(
                prompt_tokens=10, completion_tokens=10, served_model="fake-faz12"
            )

    class Wall:
        def build_context_summary(self, compact: bool = False) -> str:
            return "=== MOCK CONTEXT ==="

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def verified_modules(self) -> list[str]:
            return []

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail="BSD/Cand.lean:12:4: error: unknown identifier 'bsd_weak_rank_eq'",
            )

    def _prepare(name: str) -> tuple[Path, BSDProofDAG, BSDResearchJournal, Any]:
        base = tmp_path / name
        base.mkdir(parents=True, exist_ok=True)
        dag_path = base / "goal_dag.json"
        dag = BSDProofDAG(dag_path)
        journal = BSDResearchJournal(base)
        knowledge = BSDKnowledgeStore(uploads_dir=base / "uploads")
        statement = dag.nodes[nid].lean_type
        for i in range(3):
            journal.record_attempt(
                _attempt_entry(f"PREV_{i}", nid, statement=statement, error_count=4)
            )
        return dag_path, dag, journal, knowledge

    # (1) Değişmemiş hedefte yeniden başlatma kısıtı korur.
    dag_path_a, _dag_a, journal_a, knowledge_a = _prepare("unchanged")
    restarted = BSDProofDAG(dag_path_a)
    history_a = journal_a.load_attempts(limit=0)
    assert nid in restarted.compute_repeat_constraints(
        history_a, worker_focus="all", verified_modules=[]
    )
    model_a = Model()
    explorer_a = BSDZeroEscapeExplorer(Wall(), restarted, journal_a, knowledge_a)  # type: ignore[arg-type]
    explorer_a.run_node_attempt(model_a, attempt_id="CTRL_1", node_id=nid, max_turns=1, worker_focus="all")
    assert model_a.prompts and "REPEAT LIMIT ACTIVE" in model_a.prompts[0]

    # (2) Hedef ifadesi değişir ve yeniden yüklenir → yeni deneme olmadan eski kısıt düşer.
    dag_path_b, dag_b, journal_b, knowledge_b = _prepare("changed")
    dag_b.nodes[nid].lean_type = f"{dag_b.nodes[nid].lean_type} ∧ True"
    dag_b.save()
    reloaded = BSDProofDAG(dag_path_b)
    assert reloaded.nodes[nid].lean_type.endswith("∧ True")
    history_b = journal_b.load_attempts(limit=0)
    assert reloaded.compute_repeat_constraints(
        history_b, worker_focus="all", verified_modules=[]
    ) == {}

    reloaded.pin_node(nid, True)
    sel = reloaded.select_targets(
        count=1,
        weak_bsd_only=True,
        attempt_history=history_b,
        worker_focus="all",
        verified_modules=[],
    )
    assert sel["nodes"][0].node_id == nid
    assert sel["report"]["deferred_repeat"] == []

    model_b = Model()
    explorer_b = BSDZeroEscapeExplorer(Wall(), reloaded, journal_b, knowledge_b)  # type: ignore[arg-type]
    explorer_b.run_node_attempt(model_b, attempt_id="CHG_1", node_id=nid, max_turns=1, worker_focus="all")
    assert model_b.prompts and "REPEAT LIMIT ACTIVE" not in model_b.prompts[0]


# ---------------------------------------------------------------------------
# Faz 2 — gövde normalleştirmesi yalnız doğrulanmış ad alanı ve geçici bildirim adı
# ---------------------------------------------------------------------------
def test_faz2_normalization_keeps_real_names_literals_and_namespace_prefixes() -> None:
    from reinmann.experiments.bsd_proof_dag import normalize_proof_body, proof_body_fingerprint

    def _fp(code: str, ns: str, aid: str) -> str:
        return proof_body_fingerprint(code, attempt_namespace=ns, attempt_id=aid)

    ns1, aid1 = "BSD.Verified.Attempt_a1", "a1"
    ns2, aid2 = "BSD.Verified.Attempt_a2", "a2"

    # (1) Deneme kimliği gerçek bir lemma adının İÇİNDE geçerse eşitleme yapılmaz:
    # farklı gerçek lemma referanslı iki ispat aynı özete düşmemeli.
    ref1 = f"namespace {ns1}\ntheorem t : True := foo_{aid1}\nend {ns1}\n"
    ref2 = f"namespace {ns2}\ntheorem t : True := foo_{aid2}\nend {ns2}\n"
    assert _fp(ref1, ns1, aid1) != _fp(ref2, ns2, aid2)
    assert f"foo_{aid1}" in normalize_proof_body(ref1, attempt_namespace=ns1, attempt_id=aid1)

    # (2) Metin sabitleri korunur; sabit içindeki kimlik eşitlik üretmez.
    lit1 = f'namespace {ns1}\ntheorem t : True := by\n  have s := "{aid1}"\n  trivial\nend {ns1}\n'
    lit2 = f'namespace {ns2}\ntheorem t : True := by\n  have s := "{aid2}"\n  trivial\nend {ns2}\n'
    assert _fp(lit1, ns1, aid1) != _fp(lit2, ns2, aid2)
    assert f'"{aid1}"' in normalize_proof_body(lit1, attempt_namespace=ns1, attempt_id=aid1)

    # (3) Doğrulanmış ad alanının uzantısı olan FARKLI bir ad alanı bozulmaz.
    prefixed = f"namespace {ns1}\ntheorem t : True := {ns1}_2.helper\nend {ns1}\n"
    norm_prefixed = normalize_proof_body(prefixed, attempt_namespace=ns1, attempt_id=aid1)
    assert f"{ns1}_2" in norm_prefixed
    assert "<ATTEMPT_NS>_2" not in norm_prefixed

    # (4) Bildirilmemiş (yalnız referans verilen) ad, geçici bildirim adı olsa bile korunur.
    ref_only = f"namespace {ns1}\ntheorem main_{aid1} : True := helper_{aid1}\nend {ns1}\n"
    norm_ref_only = normalize_proof_body(ref_only, attempt_namespace=ns1, attempt_id=aid1)
    assert f"helper_{aid1}" in norm_ref_only
    assert f"main_{aid1}" not in norm_ref_only

    # (5) Belirsizlik: kimliği taşıyan BİRDEN ÇOK bildirim adı varsa hiçbiri eşitlenmez.
    amb1 = (
        f"namespace {ns1}\ntheorem main_{aid1} : True := trivial\n"
        f"lemma helper_{aid1} : True := trivial\nend {ns1}\n"
    )
    amb2 = (
        f"namespace {ns2}\ntheorem main_{aid2} : True := trivial\n"
        f"lemma helper_{aid2} : True := trivial\nend {ns2}\n"
    )
    amb_norm = normalize_proof_body(amb1, attempt_namespace=ns1, attempt_id=aid1)
    assert f"main_{aid1}" in amb_norm and f"helper_{aid1}" in amb_norm
    assert _fp(amb1, ns1, aid1) != _fp(amb2, ns2, aid2)

    # (6) Tek ve belirsiz olmayan geçici bildirim adı ile açık referansları kararlılaşır.
    tmp1 = (
        f"namespace {ns1}\ntheorem main_{aid1} : True := trivial\n"
        f"theorem u : True := main_{aid1}\ntheorem v : True := {ns1}.main_{aid1}\nend {ns1}\n"
    )
    tmp2 = (
        f"namespace {ns2}\ntheorem main_{aid2} : True := trivial\n"
        f"theorem u : True := main_{aid2}\ntheorem v : True := {ns2}.main_{aid2}\nend {ns2}\n"
    )
    assert _fp(tmp1, ns1, aid1) == _fp(tmp2, ns2, aid2)


# ---------------------------------------------------------------------------
# Faz 2 — tek tanıdan yapılandırılmış karar
# ---------------------------------------------------------------------------
# Aşağıdaki tanı metinleri salt okunur canlı günlükten
# (reports/bsd_dag/research_journal.jsonl) alınmıştır; yalnız dizin kısmı kısaltılmıştır.
_FAZ2_TYPE_MISMATCH = (  # BSD_W0017_A00017
    "C:\\cand\\C_BSD_W0017_A00017_T3_599784.lean:21:2: error: Type mismatch\n"
    "  hL1\n"
    "has type\n"
    "  L 1 ≠ 0\n"
    "but is expected to have type\n"
    "  Module.rank ℤ E.Point = 0\n"
)
_FAZ2_APP_TYPE_MISMATCH = (  # BSD_W0013_A00013
    "C:\\cand\\C_BSD_W0013_A00013_T5_296649.lean:20:72: error: Application type mismatch: The argument\n"
    "  ?m.15\n"
    "has type\n"
    "  AddSubgroup E.Point\n"
    "but is expected to have type\n"
    "  AddSubgroup ℤ\n"
    "in the application\n"
    "  AddSubgroup.map (AddMonoidHom.id ℤ) ?m.15\n"
)
_FAZ2_TWO_DIAGNOSTICS = (  # BSD_W0004_A00004: bir uyarı + üç ayrı hata
    "C:\\cand\\C_BSD_W0004_A00004_T5_579241.lean:5:0: warning: This file has no module docstring.\n"
    "\n"
    "Note: This linter can be disabled with `set_option linter.style.moduleDocstring false`\n"
    "C:\\cand\\C_BSD_W0004_A00004_T5_579241.lean:22:15: error: expected token\n"
    "C:\\cand\\C_BSD_W0004_A00004_T5_579241.lean:18:8: error(lean.unknownIdentifier): "
    "Unknown constant `Module.isTorsion_iff`\n"
    "C:\\cand\\C_BSD_W0004_A00004_T5_579241.lean:15:38: error: unsolved goals\n"
    "case hq\n"
    "E : Affine ℚ\n"
    "⊢ ℚ\n"
)
_FAZ2_UNKNOWN_NAME = (  # BSD_W0014_A00014
    "C:\\cand\\C_BSD_W0014_A00014_T5_343444.lean:33:13: error(lean.unknownIdentifier): "
    "Unknown constant `WeierstrassCurve.Affine.naiveHeight`\n"
)
_FAZ2_OPEN_GOAL = (  # BSD_W0004_A00004, "unsolved goals" tanısı
    "C:\\cand\\C_BSD_W0004_A00004_T5_579241.lean:15:38: error: unsolved goals\n"
    "case hq\n"
    "E : Affine ℚ\n"
    "inst✝ : WeierstrassCurve.IsElliptic E\n"
    "hTorsion : ∀ (P : E.Point), ∃ n, n ≠ 0 ∧ n • P = 0\n"
    "hT : Module.IsTorsion ℤ E.Point\n"
    "⊢ ℚ\n"
)
_FAZ2_TACTIC = (  # BSD_W0005_A00005, turn 1
    "C:\\cand\\C_BSD_W0005_A00005_T1_740102.lean:16:2: error: Tactic `rfl` failed: The left-hand side\n"
    "  Cardinal.toNat 0\n"
    "is not definitionally equal to the right-hand side\n"
    "  0\n"
    "\n"
    "E : WeierstrassCurve.Affine ℚ\n"
    "inst✝ : WeierstrassCurve.IsElliptic E\n"
    "hTorsion : ∀ (P : E.Point), ∃ n, n ≠ 0 ∧ n • P = 0\n"
    "hrank : Module.rank ℤ E.Point = 0\n"
    "⊢ Cardinal.toNat 0 = 0\n"
)
_FAZ2_SYNTAX = (  # BSD_W0015_A00015, turn 1
    "C:\\cand\\C_BSD_W0015_A00015_T1_522998.lean:30:18: error: unexpected token 'in'; expected ','\n"
)
_FAZ2_ENVIRONMENT = (  # BSD_W0039_A00039
    "C:\\cand\\C_BSD_W0039_A00039_T5_660622.lean:1:0: error: object file "
    "'C:\\lake\\build\\lib\\lean\\BSD\\Verified\\V_BSD_W0037_A00037_T1_118027.olean' of module "
    "BSD.Verified.V_BSD_W0037_A00037_T1_118027 does not exist\n"
)
_FAZ2_TIMEOUT = (  # BSD_W0035_A00035, ikinci tanı
    "C:\\cand\\C_BSD_W0035_A00035_T5_738517.lean:32:0: error: (deterministic) timeout at `whnf`, "
    "maximum number of heartbeats (800000) has been reached\n"
    "\n"
    "Note: Use `set_option maxHeartbeats <num>` to set the limit.\n"
)
_FAZ2_UNKNOWN_OUTPUT = "derleyici çıktısı tanı biçiminde değil\n"  # SENTETİK örnek


def test_faz2_diagnosis_multiline_type_mismatch_and_two_diagnostics() -> None:
    from reinmann.experiments.bsd_proof_dag import diagnose_first_lean_error

    d1 = diagnose_first_lean_error(_FAZ2_TYPE_MISMATCH)
    assert d1["class"] == "TYPE_MISMATCH"
    assert d1["location"]["line"] == 21 and d1["location"]["column"] == 2
    assert d1["given_type"] == "L 1 ≠ 0"
    assert d1["expected_type"] == "Module.rank ℤ E.Point = 0"
    assert d1["offending_expr"] == "hL1"
    assert d1["missing_fields"] == []
    assert d1["error_count"] == 1
    assert "side by side" in d1["action"]

    d2 = diagnose_first_lean_error(_FAZ2_APP_TYPE_MISMATCH)
    assert d2["class"] == "TYPE_MISMATCH"
    assert d2["given_type"] == "AddSubgroup E.Point"
    assert d2["expected_type"] == "AddSubgroup ℤ"
    assert d2["offending_expr"] == "?m.15"
    assert d2["application"] == "AddSubgroup.map (AddMonoidHom.id ℤ) ?m.15"

    # İki ayrı tanı + öncesinde uyarı: ilk ESAS HATA seçilir, uyarı atlanır.
    d3 = diagnose_first_lean_error(_FAZ2_TWO_DIAGNOSTICS)
    assert d3["class"] == "SYNTAX"
    assert d3["location"]["line"] == 22 and d3["location"]["column"] == 15
    assert d3["severity"] == "error"
    assert d3["error_count"] == 3
    assert "module docstring" not in d3["block"]


def test_faz2_diagnosis_unknown_name_open_goal_tactic_and_syntax() -> None:
    from reinmann.experiments.bsd_proof_dag import diagnose_first_lean_error

    u = diagnose_first_lean_error(_FAZ2_UNKNOWN_NAME)
    assert u["class"] == "UNKNOWN_IDENTIFIER"
    assert u["missing_name"] == "WeierstrassCurve.Affine.naiveHeight"
    assert u["missing_fields"] == []
    assert "INDEX CANDIDATES" in u["action"] and "candidates only" in u["action"]
    assert "NOT Lean-verified" in u["action"]

    g = diagnose_first_lean_error(_FAZ2_OPEN_GOAL)
    assert g["class"] == "OPEN_GOAL"
    assert "⊢ ℚ" in g["open_goal"]
    assert any(h.startswith("hTorsion :") for h in g["local_hypotheses"])
    assert any(h.startswith("E :") for h in g["local_hypotheses"])

    t = diagnose_first_lean_error(_FAZ2_TACTIC)
    assert t["class"] == "TACTIC"
    assert t["failing_tactic"] == "rfl"
    assert any(h.startswith("hrank :") for h in t["local_hypotheses"])
    assert t["missing_fields"] == []

    s = diagnose_first_lean_error(_FAZ2_SYNTAX)
    assert s["class"] == "SYNTAX"
    assert s["location"]["line"] == 30 and s["location"]["column"] == 18
    assert s["missing_fields"] == ["nearby_lines"]

    s_with_code = diagnose_first_lean_error(_FAZ2_SYNTAX, lean_code="import Statement\n" * 40)
    assert s_with_code["class"] == "SYNTAX"
    assert "Nearby lines:" not in s_with_code["nearby_lines"]
    assert "  27 |" in s_with_code["nearby_lines"]
    assert s_with_code["missing_fields"] == []


def test_faz2_diagnosis_environment_timeout_and_unknown_are_not_mathematical() -> None:
    from reinmann.experiments.bsd_proof_dag import diagnose_first_lean_error

    env = diagnose_first_lean_error(_FAZ2_ENVIRONMENT)
    assert env["class"] == "ENVIRONMENT"
    assert "ENVIRONMENT" in env["non_mathematical_signals"]
    assert "NOT recorded as a mathematical failure" in env["action"]
    assert env["given_type"] == "" and env["expected_type"] == "" and env["missing_name"] == ""

    tmo = diagnose_first_lean_error(_FAZ2_TIMEOUT)
    assert tmo["class"] == "TIMEOUT"
    assert "TIMEOUT" in tmo["non_mathematical_signals"]
    assert "NOT recorded as a mathematical failure" in tmo["action"]

    unk = diagnose_first_lean_error(_FAZ2_UNKNOWN_OUTPUT)
    assert unk["class"] == "UNKNOWN"
    assert unk["location"] == {}
    assert unk["missing_fields"] == []
    assert unk["given_type"] == "" and unk["expected_type"] == "" and unk["missing_name"] == ""
    assert "no class asserted" in unk["action"]

    empty = diagnose_first_lean_error("")
    assert empty["class"] == "NO_DIAGNOSTIC"
    assert empty["error_count"] == 0

    warn_only = diagnose_first_lean_error(
        "C:\\cand\\C.lean:5:0: warning: This file has no module docstring.\n"
    )
    assert warn_only["class"] == "NO_ERROR"
    assert warn_only["error_count"] == 0


class _Faz2Search:
    """Taklit Mathlib araması: beş aday döndürür; hiçbir Lean doğrulaması yapmaz."""

    IMPORTABLE_LEAN_SOURCES = ("mathlib",)

    def lookup_rh_grh_for_node(self, *_a: Any, **_kw: Any) -> list[dict[str, Any]]:
        return []

    def lookup_for_target_type(self, *_a: Any, **_kw: Any) -> list[dict[str, Any]]:
        return []

    def lookup_for_compiler_errors(self, *_a: Any, **_kw: Any) -> list[dict[str, Any]]:
        return []

    def extract_search_queries(self, *_a: Any, **_kw: Any) -> list[str]:
        return []

    def extract_rh_search_queries(self, *_a: Any, **_kw: Any) -> list[str]:
        return []

    def search(self, *_a: Any, **_kw: Any) -> list[dict[str, Any]]:
        return []

    def search_rh_grh_corpus(self, *_a: Any, **_kw: Any) -> list[dict[str, Any]]:
        return []

    def lookup_decl_names(self, *_a: Any, **_kw: Any) -> dict[str, dict[str, Any]]:
        return {}

    def format_search_results(self, _hits: Any, heading: str = "") -> str:
        return ""

    def suggest_similar_names(self, _name: str, limit: int = 3) -> list[dict[str, Any]]:
        return [
            {
                "module": f"Mathlib.Fake{i}",
                "full_name": f"Fake.lemma_{i}",
                "signature": f"(h{i} : Nat) : Nat",
            }
            for i in range(5)
        ]


def _faz2_run_explorer(
    tmp_path: Path,
    *,
    diagnostics_per_turn: list[str],
    attempt_id: str = "F2_1",
) -> dict[str, Any]:
    from reinmann.experiments.bsd_proof_dag import proof_body_fingerprint

    dag = BSDProofDAG(tmp_path / "goal_dag.json")
    journal = BSDResearchJournal(tmp_path)
    knowledge = BSDKnowledgeStore(uploads_dir=tmp_path / "uploads")

    calls: list[dict[str, Any]] = []
    submitted: list[str] = []

    class Model:
        model_id = "fake-primary"
        family = "test"

        def generate(self, req: Any) -> tuple[Extracted, Usage]:
            n = len(calls) + 1
            body = f"theorem t{n} : True := trivial"
            txt = (
                f"[IDEA]: deneme {n}\n"
                "[MODE]: DIRECT_CLOSE\n"
                "```lean\nimport Statement\n"
                f"namespace BSD.Verified.Mock\n{body}\nend BSD.Verified.Mock\n```"
            )
            calls.append({"prompt": req.prompt, "model_id": self.model_id})
            return Extracted(ParseStatus.OK, raw=txt, cleaned=txt), Usage(
                prompt_tokens=10, completion_tokens=10, served_model=self.model_id
            )

    class RepairModel(Model):
        model_id = "fake-repair"

    class Wall:
        def __init__(self) -> None:
            self.calls = 0

        def build_context_summary(self) -> str:
            return "=== MOCK CONTEXT ==="

        def get_referenced_verified_definitions(self, *_a: Any, **_kw: Any) -> str:
            return ""

        def verified_modules(self) -> list[str]:
            return []

        def existing_verified_namespaces(self) -> set[str]:
            return set()

        def submit_dag_direct_close(self, lean_code: str, **kwargs: Any) -> WallSubmissionResult:
            submitted.append(lean_code)
            detail = diagnostics_per_turn[min(self.calls, len(diagnostics_per_turn) - 1)]
            self.calls += 1
            return WallSubmissionResult(
                accepted=False,
                stage_reached="GATE_3_LAKE_BUILD",
                rejection_code="LEAN_COMPILE_ERROR",
                rejection_detail=detail,
            )

    explorer = BSDZeroEscapeExplorer(  # type: ignore[arg-type]
        Wall(), dag, journal, knowledge, mathlib_search=_Faz2Search()  # type: ignore[arg-type]
    )
    entry = explorer.run_node_attempt(
        Model(),
        attempt_id=attempt_id,
        node_id="SEED_HASSE_WEIL_RAT",
        max_turns=len(diagnostics_per_turn),
        repair_model=RepairModel(),
    )
    ns = f"BSD.Verified.Attempt_{attempt_id}"
    digests = [proof_body_fingerprint(c, attempt_namespace=ns, attempt_id=attempt_id) for c in submitted]
    return {"entry": entry, "calls": calls, "submitted": submitted, "digests": digests}


def test_faz2_explorer_repair_request_carries_candidate_bound_diagnosis(tmp_path: Path) -> None:
    unknown = (
        "C:\\cand\\C_T1.lean:11:8: error(lean.unknownIdentifier): "
        "Unknown constant `Module.rank_eq_zero_iff`\n"
    )
    out = _faz2_run_explorer(
        tmp_path,
        diagnostics_per_turn=[unknown, _FAZ2_TYPE_MISMATCH, _FAZ2_OPEN_GOAL, _FAZ2_TACTIC],
    )
    calls = out["calls"]
    digests = out["digests"]
    assert len(calls) == 4
    assert len(digests) == 4

    # İki başarısız onarım sonrası ana modele dönüş: ana, onarım, onarım, ana.
    assert [c["model_id"] for c in calls] == [
        "fake-primary",
        "fake-repair",
        "fake-repair",
        "fake-primary",
    ]

    p2 = calls[1]["prompt"]
    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 1" in p2
    assert f"(candidate digest `{digests[0]}`)" in p2
    assert "Class: UNKNOWN_IDENTIFIER" in p2
    assert "Missing name: `Module.rank_eq_zero_iff`" in p2
    assert "Required action:" in p2 and "NOT Lean-verified" in p2
    assert "INDEX CANDIDATES" in p2
    assert p2.count("- `Fake.lemma_") == 3  # en fazla üç aday
    assert "PROBABLE CORRECT MATHLIB DECLARATIONS" not in p2
    assert "DO NOT EXIST" not in p2
    assert "real declarations instead" not in p2

    p3 = calls[2]["prompt"]
    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 2" in p3
    assert f"(candidate digest `{digests[1]}`)" in p3
    assert "Class: TYPE_MISMATCH" in p3
    assert "Given type:    L 1 ≠ 0" in p3
    assert "Expected type: Module.rank ℤ E.Point = 0" in p3
    assert "Offending expression: `hL1`" in p3
    # Eski adayın tanısı ve özeti yeni adaya taşınmaz.
    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 1" not in p3
    assert f"(candidate digest `{digests[0]}`)" not in p3
    assert "Missing name: `Module.rank_eq_zero_iff`" not in p3

    p4 = calls[3]["prompt"]
    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 3" in p4
    assert f"(candidate digest `{digests[2]}`)" in p4
    assert "Class: OPEN_GOAL" in p4
    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 2" not in p4
    assert f"(candidate digest `{digests[1]}`)" not in p4

    entry = out["entry"]
    assert entry["diagnosis"]["class"] == "TACTIC"
    assert [t["diagnosis"]["class"] for t in entry["turn_history"]] == [
        "UNKNOWN_IDENTIFIER",
        "TYPE_MISMATCH",
        "OPEN_GOAL",
        "TACTIC",
    ]


def test_faz2_explorer_does_not_repeat_identical_diagnosis(tmp_path: Path) -> None:
    out = _faz2_run_explorer(
        tmp_path,
        diagnostics_per_turn=[_FAZ2_TACTIC, _FAZ2_TACTIC, _FAZ2_TACTIC, _FAZ2_TACTIC],
    )
    calls = out["calls"]
    digests = out["digests"]
    assert len(calls) == 4

    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 1" in calls[1]["prompt"]
    assert "Class: TACTIC" in calls[1]["prompt"]
    assert "Failing tactic: `rfl`" in calls[1]["prompt"]

    p3 = calls[2]["prompt"]
    assert "Same diagnosis class and location as Turn 1" in p3
    assert "STRUCTURED DIAGNOSIS OF THE CANDIDATE SUBMITTED IN TURN 2" not in p3
    assert "Class: TACTIC" not in p3
    assert f"(candidate digest `{digests[1]}`)" in p3  # yine de yeni adaya bağlı

    p4 = calls[3]["prompt"]
    assert "Same diagnosis class and location as Turn 2" in p4
    assert f"(candidate digest `{digests[2]}`)" in p4















