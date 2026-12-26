from __future__ import annotations

import os
import re
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.carevoice_maintainer.config import MaintainerConfig, run_cmd
from agents.carevoice_maintainer.constitution import (
    ConstitutionViolation,
    assert_not_paused,
    get_current_branch,
    is_working_tree_clean,
    validate_branch_target,
    validate_command,
    validate_diff_full,
    validate_working_tree_full,
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "task").lower()).strip("-")[:32] or "task"


def create_isolated_branch(cfg: MaintainerConfig, task_id: str) -> str:
    """Create and check out auto-agent/YYYYMMDD-HHMM-<slug> from cfg.base_branch."""
    assert_not_paused(cfg)
    cur = get_current_branch(cfg.repo_root)
    if cur in {"main", "master"}:
        raise ConstitutionViolation(f"Refusing to branch directly while on protected branch '{cur}'.")
    if not is_working_tree_clean(cfg.repo_root):
        raise ConstitutionViolation(
            "Working tree has uncommitted changes. Commit or stash your edits before running autonomous Builder."
        )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    branch_name = f"auto-agent/{stamp}-{_slug(task_id)}"
    target_check = validate_branch_target(branch_name)
    if not target_check.ok:
        raise ConstitutionViolation(target_check.reason)

    res = run_cmd(["git", "checkout", "-b", branch_name, cfg.base_branch], cwd=cfg.repo_root, timeout=20)
    if res.returncode != 0:
        raise RuntimeError(f"Could not create branch '{branch_name}' from '{cfg.base_branch}': {res.stderr.strip()}")
    return branch_name


def apply_validated_patch(cfg: MaintainerConfig, diff_text: str) -> dict[str, Any]:
    """Validate a unified diff against ALL Constitution gates before applying it."""
    assert_not_paused(cfg)
    check = validate_diff_full(diff_text, cfg)
    if not check.ok:
        return {"applied": False, "reason": check.reason, "violations": check.violations}

    proc = subprocess.run(
        ["git", "apply", "--check", "-"],
        cwd=str(cfg.repo_root),
        input=diff_text,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        return {"applied": False, "reason": "Unified diff failed git apply --check.", "violations": [proc.stderr.strip()[:300]]}

    apply_proc = subprocess.run(
        ["git", "apply", "-"],
        cwd=str(cfg.repo_root),
        input=diff_text,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if apply_proc.returncode != 0:
        return {"applied": False, "reason": "git apply failed.", "violations": [apply_proc.stderr.strip()[:300]]}
    return {"applied": True, "reason": check.reason, "violations": []}


def execute_builder_for_task(
    cfg: MaintainerConfig,
    task: dict[str, Any],
    *,
    last_error: str = "",
) -> dict[str, Any]:
    """Execute one bounded patch attempt via pluggable AGENT_EXECUTOR_CMD or report ready-for-Antigravity.

    Never edits files when no executor is configured; returns cleanly with prompt path so
    Antigravity Automations can execute NEXT_PROMPT.md natively.
    """
    assert_not_paused(cfg)

    if not cfg.executor_cmd:
        return {
            "executed": False,
            "mode": "prompt_ready_for_antigravity",
            "reason": "No AGENT_EXECUTOR_CMD configured — execute NEXT_PROMPT.md via Antigravity Automations or supply an executor hook.",
        }

    cmd_check = validate_command(cfg.executor_cmd)
    if not cmd_check.ok:
        raise ConstitutionViolation(cmd_check.reason)

    env = dict(os.environ)
    env["CAREVOICE_TASK_ID"] = str(task.get("id", ""))
    env["CAREVOICE_NEXT_PROMPT"] = str(cfg.next_prompt_path)
    env["CAREVOICE_ALLOWED_FILES"] = ",".join(str(f) for f in (task.get("allowed_files") or []))
    env["CAREVOICE_LAST_ERROR"] = last_error[:2000]
    parts = shlex.split(cfg.executor_cmd)
    res = run_cmd(parts, cwd=cfg.repo_root, env=env, timeout=300)
    if res.returncode != 0:
        return {"executed": False, "mode": "executor_failed", "reason": (res.stderr or res.stdout).strip()[:400]}

    gate = validate_working_tree_full(cfg.repo_root, cfg)
    if not gate.ok:
        run_cmd(["git", "checkout", "--", "."], cwd=cfg.repo_root, timeout=20)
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
        return {"executed": False, "mode": "blocked_by_constitution", "reason": gate.reason, "violations": gate.violations}
    return {"executed": True, "mode": "external_executor", "reason": gate.reason}
