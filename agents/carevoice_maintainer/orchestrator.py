#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Allow running directly as `python3 agents/carevoice_maintainer/orchestrator.py`
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from agents.carevoice_maintainer.builder_agent import create_isolated_branch, execute_builder_for_task
from agents.carevoice_maintainer.config import MaintainerConfig, run_cmd
from agents.carevoice_maintainer.constitution import (
    ConstitutionViolation,
    assert_not_paused,
    get_current_branch,
    is_paused,
    read_memory_telemetry,
)
from agents.carevoice_maintainer.gatekeeper_agent import (
    append_run_history,
    verify_and_commit_or_rollback,
    write_latest_report,
)
from agents.carevoice_maintainer.inspector_agent import run_inspector
from agents.carevoice_maintainer.prompt_architect_agent import run_prompt_architect
from agents.carevoice_maintainer.qa_verifier_agent import run_qa_verifier


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _acquire_lock(cfg: MaintainerConfig) -> None:
    payload = json.dumps({"pid": os.getpid(), "started_at": datetime.now(timezone.utc).isoformat()})
    for _ in range(2):
        try:
            fd = os.open(str(cfg.lock_file_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            return
        except FileExistsError:
            try:
                raw = cfg.lock_file_path.read_text(encoding="utf-8", errors="ignore")
                info = json.loads(raw)
                pid = int(info.get("pid") or 0)
                if pid > 0 and not _pid_alive(pid):
                    cfg.lock_file_path.unlink(missing_ok=True)
                    continue
            except Exception:
                pass
            raise RuntimeError(f"Another maintainer run holds lockfile {cfg.lock_file_path}.")
    raise RuntimeError(f"Could not acquire lockfile {cfg.lock_file_path}.")


def _release_lock(cfg: MaintainerConfig) -> None:
    try:
        if cfg.lock_file_path.exists():
            cfg.lock_file_path.unlink()
    except OSError:
        pass


def print_status(cfg: MaintainerConfig) -> int:
    branches = run_cmd(["git", "branch", "--list", "auto-agent/*"], cwd=cfg.repo_root, timeout=10).stdout.strip()
    queue_files = sorted(p.name for p in cfg.queue_dir.glob("*.md")) if cfg.queue_dir.exists() else []
    mem = read_memory_telemetry()
    payload = {
        "paused": is_paused(cfg),
        "branch": get_current_branch(cfg.repo_root),
        "base_branch": cfg.base_branch,
        "auto_merge_to_dev": cfg.auto_merge_to_dev,
        "max_files_modified": cfg.max_files_modified,
        "max_net_diff_lines": cfg.max_net_diff_lines,
        "executor_configured": bool(cfg.executor_cmd),
        "ram_available_mb": mem.get("mem_available_mb"),
        "latest_report_exists": cfg.latest_report_path.exists(),
        "next_prompt_exists": cfg.next_prompt_path.exists(),
        "pending_queue_count": len(queue_files),
        "pending_queue": queue_files[:10],
        "auto_agent_branches": [b.strip("* ") for b in branches.splitlines() if b.strip()],
    }
    print(json.dumps(payload, indent=2))
    return 0


def run_cycle(
    cfg: MaintainerConfig,
    *,
    mode: str,
    run_playwright: bool,
    run_ai_smoke: bool,
) -> dict:
    assert_not_paused(cfg)
    inspector = run_inspector(cfg)
    qa = run_qa_verifier(cfg, run_playwright=run_playwright, run_ai_smoke=run_ai_smoke)

    architect = None
    notes: list[str] = []
    status = "healthy" if (qa.get("all_passed") and not any(f.get("priority") in {"P0", "P1"} for f in inspector.get("findings", []))) else "issues_found"

    if mode in {"plan", "fix-one", "loop"}:
        architect = run_prompt_architect(cfg, inspector, qa)

    if mode in {"fix-one", "loop"} and architect:
        task = architect["top_task"]
        if task.get("status") == "advisory" or (task.get("priority") == "P3" and not cfg.include_p3):
            notes.append("No P0–P2 issues queued; skipped autonomous code mutation (pass --include-p3 to opt in).")
        elif task.get("status") == "needs_human_review":
            notes.append(f"Top task `{task['id']}` exhausted autonomous retries; awaiting human review.")
            status = "needs_human_review"
        elif not cfg.executor_cmd:
            notes.append("No AGENT_EXECUTOR_CMD configured — skipped branch creation; execute NEXT_PROMPT.md via Antigravity Automations.")
            status = "prompt_ready"
        else:
            orig_branch = get_current_branch(cfg.repo_root)
            try:
                branch_name = create_isolated_branch(cfg, task["id"])
                notes.append(f"Created isolated branch `{branch_name}` from `{cfg.base_branch}`.")
                last_err = ""
                for attempt in range(cfg.max_retries + 1):
                    assert_not_paused(cfg)
                    exec_res = execute_builder_for_task(cfg, task, last_error=last_err)
                    if not exec_res.get("executed"):
                        notes.append(f"Builder paused/skipped ({exec_res.get('mode')}): {exec_res.get('reason')}")
                        status = "prompt_ready"
                        break
                    gate = verify_and_commit_or_rollback(
                        cfg,
                        task=task,
                        qa_runner=lambda: run_qa_verifier(cfg, run_playwright=run_playwright, run_ai_smoke=False),
                        base_branch=orig_branch,
                        auto_rollback=(attempt == cfg.max_retries),
                    )
                    if gate.get("ok"):
                        status = "fixed_on_branch"
                        notes.append(f"Committed `{gate['commit']}` on `{gate['branch']}`.")
                        break
                    last_err = json.dumps(gate.get("reason") or gate.get("qa", {}))[:1500]
                    notes.append(f"Attempt {attempt + 1} failed Gatekeeper: {gate.get('status')}")
            except ConstitutionViolation as exc:
                notes.append(f"Constitution guard blocked mutation: {exc}")
                status = "blocked_by_constitution"

    write_latest_report(
        cfg,
        mode=mode,
        status=status,
        inspector_data=inspector,
        qa_data=qa,
        architect_data=architect,
        notes=notes,
    )
    append_run_history(cfg, {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "status": status,
        "branch": inspector.get("branch"),
        "pytest_passed": (qa.get("pytest") or {}).get("passed", 0),
        "pytest_failed": (qa.get("pytest") or {}).get("failed", 0),
        "frontend_tests_passed": (qa.get("frontend_tests") or {}).get("passed", 0),
        "playwright_ok": (qa.get("playwright") or {}).get("ok", True),
        "queue_total": (architect or {}).get("total_tasks", 0),
    })
    return {"status": status, "inspector": inspector, "qa": qa, "architect": architect, "notes": notes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareVoice Autonomous Maintainer & Optimizer Orchestrator")
    parser.add_argument("--mode", choices=("audit", "plan", "fix-one", "loop"), default="plan")
    parser.add_argument("--max-cycles", type=int, default=1)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--skip-playwright", action="store_true")
    parser.add_argument("--run-ai-smoke", action="store_true")
    parser.add_argument("--include-p3", action="store_true")
    args = parser.parse_args(argv)

    cfg = MaintainerConfig()
    if args.include_p3:
        cfg.include_p3 = True
    cfg.ensure_dirs()
    if args.status:
        return print_status(cfg)

    try:
        assert_not_paused(cfg)
    except ConstitutionViolation as exc:
        print(f"HALTED: {exc}", file=sys.stderr)
        return 2

    max_cycles = 1 if args.mode != "loop" else max(1, min(args.max_cycles, cfg.max_cycles))
    _acquire_lock(cfg)
    try:
        last_result = None
        cycles_executed = 0
        for _idx in range(max_cycles):
            cycles_executed += 1
            last_result = run_cycle(
                cfg,
                mode=args.mode,
                run_playwright=not args.skip_playwright,
                run_ai_smoke=args.run_ai_smoke,
            )
            if args.mode == "loop" and last_result["status"] in {"healthy", "prompt_ready", "blocked_by_constitution", "needs_human_review"}:
                break
        summary = {
            "mode": args.mode,
            "cycles_run": cycles_executed,
            "status": (last_result or {}).get("status"),
            "report": str(cfg.latest_report_path),
            "next_prompt": str(cfg.next_prompt_path),
            "top_task": ((last_result or {}).get("architect") or {}).get("top_task"),
        }
        print(json.dumps(summary, indent=2))
        return 0
    except ConstitutionViolation as exc:
        print(f"HALTED: {exc}", file=sys.stderr)
        return 2
    finally:
        _release_lock(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
