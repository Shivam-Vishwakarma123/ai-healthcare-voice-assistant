from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agents.carevoice_maintainer.config import MaintainerConfig, REPO_ROOT
from agents.carevoice_maintainer.constitution import (
    ConstitutionViolation,
    assert_not_paused,
    redact_secrets,
    scan_text_for_secrets,
    validate_blast_radius,
    validate_branch_target,
    validate_command,
    validate_diff_full,
    validate_modified_paths,
    validate_working_tree_full,
)
from agents.carevoice_maintainer.gatekeeper_agent import verify_and_commit_or_rollback
from agents.carevoice_maintainer.inspector_agent import _inspect_safety_invariants
from agents.carevoice_maintainer.orchestrator import _acquire_lock, _release_lock
from agents.carevoice_maintainer.prompt_architect_agent import run_prompt_architect
from agents.carevoice_maintainer.qa_verifier_agent import _parse_pytest_counts
from app.auth.security import get_current_user
from app.main import app
from app.models.user import User


def _cfg(tmp_path: Path) -> MaintainerConfig:
    root = tmp_path / "agents" / "carevoice_maintainer"
    cfg = MaintainerConfig(
        repo_root=tmp_path,
        agent_root=root,
        reports_dir=root / "reports",
        queue_dir=root / "queue",
        raw_logs_dir=root / "reports" / "raw_logs",
        next_prompt_path=root / "NEXT_PROMPT.md",
        latest_report_path=root / "reports" / "LATEST_REPORT.md",
        inspector_json_path=root / "reports" / "inspector_latest.json",
        qa_json_path=root / "reports" / "qa_latest.json",
        run_history_path=root / "reports" / "run_history.jsonl",
        pause_file_path=root / "PAUSE",
        lock_file_path=root / "maintainer.lock",
        max_files_modified=2,
        max_net_diff_lines=10,
    )
    cfg.ensure_dirs()
    return cfg


def _init_temp_git(tmp_path: Path, branch: str = "auto-agent/20261226-2200-test-rb") -> Path:
    def _git(*args: str):
        return subprocess.run(["git", *args], cwd=str(tmp_path), text=True, capture_output=True, check=True)

    _git("init", "-b", "dev")
    _git("config", "user.email", "qa@example.test")
    _git("config", "user.name", "QA")
    target = tmp_path / "hello.txt"
    target.write_text("clean\n", encoding="utf-8")
    _git("add", "hello.txt")
    _git("commit", "-m", "initial")
    _git("checkout", "-b", branch)
    return target


def test_constitution_blocks_forbidden_paths_and_main_branch():
    for bad_path in (
        ".env",
        ".env.production",
        ".qa-test-credentials.env",
        "backend/migrations/versions/0020_voice_saas_config.py",
        "compose.production.yaml",
        "agents/carevoice_maintainer/constitution.py",
        "agents/carevoice_maintainer/PAUSE",
        "../outside.py",
        "data/local.sqlite3",
    ):
        res = validate_modified_paths([bad_path])
        assert res.ok is False, f"Expected block for {bad_path}"

    assert validate_modified_paths([".env.example", "frontend/src/portal.css"]).ok is True
    assert validate_branch_target("main").ok is False
    assert validate_branch_target("dev", allow_dev_merge=False).ok is False
    assert validate_branch_target("feat/random-branch").ok is False
    assert validate_branch_target("HEAD").ok is False
    assert validate_branch_target("auto-agent/20261226-2200-fix-css").ok is True

    for bad_cmd in (
        "docker compose down -v",
        "docker-compose down --volumes",
        "docker volume rm healthcare_pgdata",
        "git push --force origin dev",
        "git checkout main",
        "alembic downgrade -1",
        "DROP TABLE users;",
        "Base.metadata.create_all(engine)",
        "cat .env",
        "rzp_" + "live_" + "secret1234",
    ):
        assert validate_command(bad_cmd).ok is False, f"Expected command block for {bad_cmd}"


def test_secret_leak_scanner_catches_all_key_types_without_echoing():
    # Construct fake synthetic tokens dynamically so the test file itself never looks like a leak.
    fake_rzp = "rzp_" + "live_" + "AbCdEfGhIjKlMn"
    fake_sk = "sk-" + "X" * 28
    fake_gsk = "gsk_" + "Y" * 28
    fake_jwt = "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 16
    fake_pg = "postgresql+psycopg://admin:supersecretpw@prod.example.com:5432/carevoice"
    fake_rzp_sec = "RAZORPAY_KEY_" + "SECRET=TopSecretRazorpay99999"

    for sample, expected_label in [
        (fake_rzp, "razorpay_live_key"),
        (fake_sk, "openai_api_key"),
        (fake_gsk, "groq_api_key"),
        (fake_jwt, "jwt_token"),
        (fake_pg, "postgres_url_with_creds"),
        (fake_rzp_sec, "razorpay_secret_assignment"),
    ]:
        res = scan_text_for_secrets(sample)
        assert res.ok is False
        assert expected_label in res.violations
        assert sample not in res.reason  # Never echo leaked secret values!
        redacted = redact_secrets(f"err: {sample}")
        assert sample not in redacted
        assert f"[REDACTED:{expected_label}]" in redacted

    assert scan_text_for_secrets("rzp_test_safe_placeholder_only").ok is True


def test_blast_radius_guard_rename_diff_and_untracked_secret_gate(tmp_path: Path):
    cfg = _cfg(tmp_path)
    assert validate_blast_radius(["a.py", "b.py"], 5, 5, cfg).ok is True
    assert validate_blast_radius(["a.py", "b.py", "c.py"], 2, 1, cfg).ok is False
    assert validate_blast_radius(["a.py"], 8, 5, cfg).ok is False

    bad_diff = "\n".join([
        "--- a/backend/migrations/versions/0001_init.py",
        "+++ b/backend/migrations/versions/0001_init.py",
        "+print('bad')",
    ])
    assert validate_diff_full(bad_diff, cfg).ok is False

    rename_diff = "\n".join([
        "diff --git a/a.py b/compose.production.yaml",
        "rename from a.py",
        "rename to compose.production.yaml",
    ])
    assert validate_diff_full(rename_diff, cfg).ok is False

    _init_temp_git(tmp_path)
    fake_sk = "sk-" + "Z" * 28
    (tmp_path / "stray_note.txt").write_text(f"leaked={fake_sk}\n", encoding="utf-8")
    tree_res = validate_working_tree_full(tmp_path, cfg)
    assert tree_res.ok is False
    assert any("openai_api_key" in v for v in tree_res.violations)
    assert fake_sk not in tree_res.reason


def test_pause_kill_switch_and_atomic_lock(tmp_path: Path):
    cfg = _cfg(tmp_path)
    assert_not_paused(cfg)
    cfg.pause_file_path.write_text("paused by operator", encoding="utf-8")
    with pytest.raises(ConstitutionViolation, match="Kill-switch active"):
        assert_not_paused(cfg)

    _acquire_lock(cfg)
    with pytest.raises(RuntimeError, match="holds lockfile"):
        _acquire_lock(cfg)
    _release_lock(cfg)

    # Stale PID lockfile should be cleanly recovered
    cfg.lock_file_path.write_text(json.dumps({"pid": 99999999}), encoding="utf-8")
    _acquire_lock(cfg)
    assert json.loads(cfg.lock_file_path.read_text(encoding="utf-8"))["pid"] == os.getpid()
    _release_lock(cfg)


def test_prompt_architect_ranks_p0_through_p3_and_keeps_regressions(tmp_path: Path):
    cfg = _cfg(tmp_path)
    cfg.run_history_path.write_text(
        "\n".join([
            json.dumps({"task_id": "SEC-1", "status": "fixed"}),
            json.dumps({"task_id": "TEST-1", "status": "needs_human_review"}),
            json.dumps({"task_id": "TEST-1", "status": "needs_human_review"}),
        ]) + "\n",
        encoding="utf-8",
    )
    inspector = {
        "findings": [
            {"id": "OPT-1", "priority": "P3", "category": "perf", "title": "Tune bundle", "evidence": "e", "files": ["a.js"], "fix_hint": "h"},
            {"id": "UI-1", "priority": "P2", "category": "ui", "title": "Fix mobile gap", "evidence": "e", "files": ["a.css"], "fix_hint": "h"},
            {"id": "SEC-1", "priority": "P0", "category": "safety", "title": "Fix triage gate", "evidence": "e", "files": ["t.py"], "fix_hint": "h"},
        ]
    }
    qa = {
        "findings": [
            {"id": "TEST-1", "priority": "P1", "category": "tests", "title": "Fix pytest", "evidence": "e", "files": ["b.py"], "fix_hint": "h"},
            {"id": "SEC-1", "priority": "P2", "category": "safety", "title": "Dup lower priority", "evidence": "e", "files": ["t.py"], "fix_hint": "h"},
        ]
    }
    arch = run_prompt_architect(cfg, inspector, qa)
    assert arch["total_tasks"] == 4
    # SEC-1 MUST NOT be suppressed even though history had status='fixed' — it is a regression!
    assert arch["top_task"]["id"] == "SEC-1"
    assert arch["top_task"]["priority"] == "P0"
    assert arch["top_task"]["is_regression"] is True
    assert arch["counts_by_priority"] == {"P0": 1, "P1": 1, "P2": 1, "P3": 1}

    by_id = {json.loads(p.read_text(encoding="utf-8"))["id"]: json.loads(p.read_text(encoding="utf-8")) for p in cfg.queue_dir.glob("*.json")}
    assert by_id["TEST-1"]["status"] == "needs_human_review"
    assert by_id["OPT-1"]["status"] == "advisory"
    assert cfg.next_prompt_path.exists()
    content = cfg.next_prompt_path.read_text(encoding="utf-8")
    assert "[P0] Fix triage gate" in content
    assert "REGRESSION" in content
    assert len(list(cfg.queue_dir.glob("*.md"))) == 4


def test_gatekeeper_auto_rollback_preserves_pause_and_queue(tmp_path: Path):
    target = _init_temp_git(tmp_path)
    cfg = _cfg(tmp_path)
    cfg.pause_file_path.write_text("pause\n", encoding="utf-8")
    cfg.next_prompt_path.write_text("# Keep me\n", encoding="utf-8")
    (cfg.queue_dir / "P1-001-keep.md").write_text("# Keep queue\n", encoding="utf-8")

    target.write_text("broken\n", encoding="utf-8")
    res = verify_and_commit_or_rollback(
        cfg,
        task={"id": "TEST-RB", "priority": "P1", "title": "Rollback test"},
        qa_runner=lambda: {"all_passed": False},
        base_branch="dev",
        auto_rollback=True,
    )
    assert res["ok"] is False
    assert res["status"] == "rolled_back"
    assert target.read_text(encoding="utf-8") == "clean\n"
    assert res["rollback"]["active_branch"] == "dev"
    assert cfg.pause_file_path.exists()
    assert cfg.next_prompt_path.exists()
    assert (cfg.queue_dir / "P1-001-keep.md").exists()


def test_gatekeeper_commits_on_auto_agent_branch_without_merging_to_dev(tmp_path: Path):
    target = _init_temp_git(tmp_path, branch="auto-agent/20261226-2201-ok-fix")
    cfg = _cfg(tmp_path)
    target.write_text("fixed\n", encoding="utf-8")

    res = verify_and_commit_or_rollback(
        cfg,
        task={"id": "FIX-1", "priority": "P2", "title": "Safe CSS fix"},
        qa_runner=lambda: {"all_passed": True},
        base_branch="dev",
        auto_rollback=True,
    )
    assert res["ok"] is True
    assert res["status"] == "committed"
    assert res["merged_to_dev"] is False
    assert res["branch"] == "auto-agent/20261226-2201-ok-fix"


def test_parse_pytest_counts_ignores_port_5432_in_traceback():
    sample = (
        'psycopg.OperationalError: connection to server at "192.168.10.116", port 5432 failed\n'
        "ERROR app.services.llm_provider: query failed (2 errors logged)\n"
        "FAILED backend/tests/test_account_boundaries.py::test_demo\n"
        "2 failed, 250 passed, 1 skipped, 3 warnings in 54.52s\n"
    )
    assert _parse_pytest_counts(sample) == (250, 2, 1, 3)


def test_real_repo_safety_invariants_pass():
    cfg = MaintainerConfig(repo_root=REPO_ROOT)
    invariants = _inspect_safety_invariants(cfg)
    assert invariants["all_ok"] is True, f"Safety invariants failed: {invariants}"


def test_maintainer_status_endpoint_rbac_strictly_platform_admin(tmp_path: Path, monkeypatch):
    cfg = _cfg(tmp_path)
    cfg.latest_report_path.write_text("# Report OK", encoding="utf-8")
    cfg.next_prompt_path.write_text("# Next Prompt", encoding="utf-8")
    (cfg.queue_dir / "P3-001-demo.json").write_text(
        json.dumps({"id": "DEMO-1", "priority": "P3", "category": "perf", "title": "Demo item", "status": "advisory"}),
        encoding="utf-8",
    )
    # Include one malformed JSON line to verify resilient per-line parsing
    cfg.run_history_path.write_text(
        "not-json\n" + json.dumps({"timestamp": "2026-12-26T17:00:00Z", "mode": "plan", "status": "healthy", "pytest_passed": 250}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MAINTAINER_DATA_DIR", str(cfg.agent_root))

    client = TestClient(app)
    try:
        unauth = client.get("/api/v1/admin/maintainer-status")
        assert unauth.status_code == 401

        for role in ("patient", "doctor", "hospital_staff", "hospital_admin"):
            app.dependency_overrides[get_current_user] = lambda r=role: User(id=99, full_name=r, email=f"{r}@example.test", password_hash="x", role=r, is_active=True)
            resp = client.get("/api/v1/admin/maintainer-status")
            assert resp.status_code == 403, f"Role {role} should be forbidden!"

        app.dependency_overrides[get_current_user] = lambda: User(id=1, full_name="Plat", email="plat@example.test", password_hash="x", role="platform_admin", is_active=True)
        ok = client.get("/api/v1/admin/maintainer-status")
        assert ok.status_code == 200
        body = ok.json()
        assert body["available"] is True
        assert body["paused"] is False
        assert body["latest_report_md"] == "# Report OK"
        assert len(body["pending_queue"]) == 1
        assert len(body["recent_runs"]) == 1
    finally:
        app.dependency_overrides.clear()
