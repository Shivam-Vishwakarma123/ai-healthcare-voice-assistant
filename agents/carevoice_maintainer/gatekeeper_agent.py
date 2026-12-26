from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from agents.carevoice_maintainer.config import MaintainerConfig, run_cmd
from agents.carevoice_maintainer.constitution import (
    get_current_branch,
    is_paused,
    redact_secrets,
    validate_branch_target,
    validate_diff_full,
    validate_working_tree_full,
)


def append_run_history(cfg: MaintainerConfig, entry: dict[str, Any]) -> None:
    cfg.ensure_dirs()
    line = json.dumps(entry, ensure_ascii=False)
    with cfg.run_history_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def rollback_working_tree(cfg: MaintainerConfig, *, branch_to_return: str | None = None) -> dict[str, Any]:
    """Safely discard uncommitted autonomous changes while preserving kill-switch, reports, and queue."""
    run_cmd(["git", "reset", "--hard", "HEAD"], cwd=cfg.repo_root, timeout=20)
    run_cmd(
        [
            "git",
            "clean",
            "-fd",
            "--exclude=agents/carevoice_maintainer/PAUSE",
            "--exclude=agents/carevoice_maintainer/maintainer.lock",
            "--exclude=agents/carevoice_maintainer/reports",
            "--exclude=agents/carevoice_maintainer/queue",
            "--exclude=agents/carevoice_maintainer/NEXT_PROMPT.md",
        ],
        cwd=cfg.repo_root,
        timeout=20,
    )
    returned_to = get_current_branch(cfg.repo_root)
    if branch_to_return and branch_to_return != returned_to:
        co = run_cmd(["git", "checkout", branch_to_return], cwd=cfg.repo_root, timeout=20)
        if co.returncode == 0:
            returned_to = branch_to_return
    return {"rolled_back": True, "active_branch": returned_to}


def write_latest_report(
    cfg: MaintainerConfig,
    *,
    mode: str,
    status: str,
    inspector_data: dict[str, Any],
    qa_data: dict[str, Any],
    architect_data: dict[str, Any] | None = None,
    notes: list[str] | None = None,
) -> None:
    cfg.ensure_dirs()
    now = datetime.now(timezone.utc).isoformat()
    mem = inspector_data.get("memory") or {}
    bundle = inspector_data.get("frontend_bundle") or {}
    largest = bundle.get("largest_js") or {}
    alembic = inspector_data.get("alembic") or {}
    ai = (inspector_data.get("assistant_health") or {}).get("data") or {}
    ai_prov = ai.get("ai_provider") or {}
    emb_prov = ai.get("embedding_provider") or {}

    pt = qa_data.get("pytest") or {}
    ft = qa_data.get("frontend_tests") or {}
    fb = qa_data.get("frontend_build") or {}
    pw = qa_data.get("playwright") or {}
    fe = inspector_data.get("frontend_reachable") or {}
    docker_svcs = (inspector_data.get("docker") or {}).get("services") or []
    docker_healthy = sum(1 for s in docker_svcs if s.get("state") == "running" and s.get("health") in {"", "healthy"})
    safety = inspector_data.get("safety_invariants") or {}
    counts = (architect_data or {}).get("counts_by_priority") or {}
    top_task = (architect_data or {}).get("top_task") or {}

    lines = [
        "# CareVoice Autonomous Maintainer — Latest Report",
        "",
        f"- **Generated:** `{now}`",
        f"- **Mode:** `{mode}`",
        f"- **Overall Status:** `{status}`",
        f"- **Branch:** `{inspector_data.get('branch', 'unknown')}` (clean={inspector_data.get('working_tree_clean')})",
        f"- **Kill-Switch (`PAUSE`):** `{'ACTIVE' if is_paused(cfg) else 'clear'}` · **Auto-Merge to `dev`:** `{str(cfg.auto_merge_to_dev).lower()}` · **Blast Cap:** `{cfg.max_files_modified} files / {cfg.max_net_diff_lines} lines`",
        f"- **Host Memory:** `{mem.get('mem_available_mb')} MB` available / `{mem.get('mem_total_mb')} MB` total · GPU: `{mem.get('gpu')}`",
        "",
        "## Health & QA Scorecard",
        "",
        "| Gate | Status | Evidence |",
        "| :--- | :--- | :--- |",
        f"| Docker Stack | `{'PASS' if docker_svcs and docker_healthy == len(docker_svcs) else 'WARN'}` | `{docker_healthy}/{len(docker_svcs)}` running/healthy (`{(inspector_data.get('docker') or {}).get('context', 'n/a')}`) |",
        f"| Backend Ready | `{'PASS' if (inspector_data.get('backend_ready') or {}).get('status_code') == 200 else 'FAIL'}` | HTTP {(inspector_data.get('backend_ready') or {}).get('status_code')} |",
        f"| Frontend Vite | `{'PASS' if fe.get('status_code') == 200 else 'FAIL'}` | HTTP {fe.get('status_code')} |",
        f"| Local AI / RAG | `{'PASS' if ai_prov.get('live_reachable') else 'WARN'}` | `{ai_prov.get('provider')}:{ai_prov.get('model')}` · RAG `{ai.get('rag_documents_count', 0)}` docs · embed=`{emb_prov.get('provider')}` |",
        f"| Alembic Schema | `{'PASS' if alembic.get('in_sync') else 'WARN'}` | `{alembic.get('current_revision', 'unknown')}` ({alembic.get('summary', 'not checked')}) |",
        f"| Safety Invariants | `{'PASS' if safety.get('all_ok') else 'FAIL'}` | `{sum(1 for v in (safety.get('checks') or {}).values() if v)}/{len(safety.get('checks') or {})}` static invariants verified |",
        f"| Backend `pytest` | `{'PASS' if pt.get('ok') else 'FAIL'}` | `{pt.get('passed', 0)}` passed, `{pt.get('failed', 0)}` failed, `{pt.get('skipped', 0)}` skipped |",
        f"| Frontend `npm test` | `{'PASS' if ft.get('ok') else 'FAIL'}` | `{ft.get('passed', 0)}` passed, `{ft.get('failed', 0)}` failed |",
        f"| Vite `npm run build` | `{'PASS' if fb.get('ok') else 'FAIL'}` | Largest JS: `{largest.get('file', 'n/a')}` (`{largest.get('gzip_kb', 'n/a')}` KB gzip) |",
        f"| Playwright Audit | `{'SKIP' if pw.get('skipped') else ('PASS' if pw.get('ok') else 'FAIL')}` | `{pw.get('screens_checked', 0)}` screens, `{pw.get('screens_with_issues', 0)}` issue(s), `{pw.get('console_errors', 0)}` console err(s) |",
        "",
    ]

    if architect_data:
        lines.extend([
            "## Prioritized Prompt Queue",
            "",
            f"- `P0`: **{counts.get('P0', 0)}** · `P1`: **{counts.get('P1', 0)}** · `P2`: **{counts.get('P2', 0)}** · `P3`: **{counts.get('P3', 0)}**",
            f"- **Top Next Prompt:** `[{top_task.get('priority', 'P3')}] {top_task.get('title', 'None')}` (`agents/carevoice_maintainer/NEXT_PROMPT.md`)",
            "",
        ])

    if notes:
        lines.extend(["## Notes", ""])
        lines.extend(f"- {redact_secrets(n)}" for n in notes)
        lines.append("")

    cfg.latest_report_path.write_text("\n".join(lines), encoding="utf-8")


def verify_and_commit_or_rollback(
    cfg: MaintainerConfig,
    *,
    task: dict[str, Any],
    qa_runner,
    base_branch: str | None = None,
    auto_rollback: bool = True,
) -> dict[str, Any]:
    """Gatekeeper: run diff/secret/blast-radius checks + full QA; commit on pass or rollback on fail."""
    active_branch = get_current_branch(cfg.repo_root)
    branch_gate = validate_branch_target(active_branch, allow_dev_merge=False, require_auto_agent_prefix=True)
    if not branch_gate.ok:
        return {"ok": False, "status": "blocked_branch", "reason": branch_gate.reason}

    # Check BOTH tracked diff AND untracked files BEFORE staging anything.
    tree_gate = validate_working_tree_full(cfg.repo_root, cfg)
    if not tree_gate.ok:
        rb = rollback_working_tree(cfg, branch_to_return=base_branch) if auto_rollback else {"rolled_back": False}
        return {
            "ok": False,
            "status": "rejected_by_constitution",
            "reason": tree_gate.reason,
            "violations": tree_gate.violations,
            "rollback": rb,
        }

    qa = qa_runner()
    if not qa.get("all_passed"):
        rb = rollback_working_tree(cfg, branch_to_return=base_branch) if auto_rollback else {"rolled_back": False}
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "task_id": task.get("id"),
            "priority": task.get("priority"),
            "branch": active_branch,
            "status": "needs_human_review",
            "reason": "regression_failed",
        }
        append_run_history(cfg, entry)
        return {"ok": False, "status": "rolled_back", "qa": qa, "rollback": rb}

    # Stage & re-verify cached diff cleanly on auto-agent/... branch (never main, never force-push)
    run_cmd(["git", "add", "-A"], cwd=cfg.repo_root, timeout=20)
    staged_diff = run_cmd(["git", "diff", "--cached"], cwd=cfg.repo_root, timeout=20).stdout
    secret_check = validate_diff_full(staged_diff, cfg)
    if not secret_check.ok:
        run_cmd(["git", "reset", "HEAD"], cwd=cfg.repo_root, timeout=20)
        rb = rollback_working_tree(cfg, branch_to_return=base_branch) if auto_rollback else {"rolled_back": False}
        return {"ok": False, "status": "blocked_staged_secret", "reason": secret_check.reason, "rollback": rb}

    commit_msg = f"chore(auto-agent): [{task.get('priority', 'P3')}] {task.get('title', task.get('id', 'update'))}"[:72]
    cm = run_cmd(["git", "commit", "-m", commit_msg], cwd=cfg.repo_root, timeout=20)
    if cm.returncode != 0:
        return {"ok": False, "status": "commit_failed", "reason": redact_secrets((cm.stderr or cm.stdout).strip())[:300]}

    commit_hash = run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=cfg.repo_root, timeout=10).stdout.strip()
    merged_to_dev = False
    if cfg.auto_merge_to_dev and cfg.base_branch == "dev":
        co_dev = run_cmd(["git", "checkout", "dev"], cwd=cfg.repo_root, timeout=20)
        if co_dev.returncode == 0:
            mg = run_cmd(["git", "merge", "--no-ff", active_branch], cwd=cfg.repo_root, timeout=30)
            merged_to_dev = mg.returncode == 0
            if not merged_to_dev:
                run_cmd(["git", "merge", "--abort"], cwd=cfg.repo_root, timeout=20)
                run_cmd(["git", "checkout", active_branch], cwd=cfg.repo_root, timeout=20)

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task_id": task.get("id"),
        "priority": task.get("priority"),
        "branch": active_branch,
        "commit": commit_hash,
        "merged_to_dev": merged_to_dev,
        "status": "fixed",
    }
    append_run_history(cfg, entry)
    return {
        "ok": True,
        "status": "committed",
        "branch": active_branch,
        "commit": commit_hash,
        "merged_to_dev": merged_to_dev,
        "qa": qa,
    }
