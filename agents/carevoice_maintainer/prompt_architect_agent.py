from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from agents.carevoice_maintainer.config import MaintainerConfig
from agents.carevoice_maintainer.constitution import IMMUTABLE_RULES, redact_secrets

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "task").lower()).strip("-")
    return slug[:48] or "task"


def _load_history_signals(cfg: MaintainerConfig, limit: int = 50) -> tuple[set[str], dict[str, int]]:
    """Inspect recent run history to detect regressions and repeated rollbacks.

    Never suppresses live failing findings (especially P0/P1 regressions).
    """
    if not cfg.run_history_path.exists():
        return set(), {}
    previously_fixed: set[str] = set()
    failed_attempts: dict[str, int] = {}
    lines = cfg.run_history_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]
    for ln in lines:
        try:
            obj = json.loads(ln)
            if not isinstance(obj, dict):
                continue
            tid = str(obj.get("task_id") or "")
            if not tid:
                continue
            status = obj.get("status")
            if status == "fixed":
                previously_fixed.add(tid)
                failed_attempts.pop(tid, None)
            elif status in {"needs_human_review", "rolled_back"}:
                failed_attempts[tid] = failed_attempts.get(tid, 0) + 1
        except json.JSONDecodeError:
            continue
    return previously_fixed, failed_attempts


def _render_task_markdown(task: dict[str, Any], cfg: MaintainerConfig) -> str:
    files_md = "\n".join(f"- `{f}`" for f in task["allowed_files"])
    rules_md = "\n".join(f"- {r}" for r in IMMUTABLE_RULES[:8])
    flags: list[str] = []
    if task.get("is_regression"):
        flags.append("`REGRESSION` (previously marked fixed — re-detected live)")
    if task.get("needs_human_review"):
        flags.append("`NEEDS_HUMAN_REVIEW` (prior autonomous retries exhausted)")
    flags_line = f"- **Flags:** {', '.join(flags)}\n" if flags else ""
    return f"""# [{task['priority']}] {task['title']}

- **Task ID:** `{task['id']}`
- **Category:** `{task['category']}`
- **Priority:** `{task['priority']}`
- **Status:** `{task.get('status', 'queued')}`
{flags_line}- **Generated:** `{task['generated_at']}`
- **Branch Rule:** Create `auto-agent/YYYYMMDD-HHMM-{_slugify(task['id'])}` from `{cfg.base_branch}` (never `main`).

## Root Cause Evidence
{redact_secrets(str(task['evidence']))}

## Exact Allowed Files
{files_md}

## Non-Negotiable Guardrails
{rules_md}

## Step-by-Step Fix Instructions
1. Inspect the exact files listed above and confirm the root cause from live evidence.
2. Apply the minimal, bounded fix (max {cfg.max_files_modified} files, max {cfg.max_net_diff_lines} diff lines).
3. Do NOT modify `.env*`, existing Alembic migrations, `constitution.py`, or weaken any RBAC/clinical safety assertion.
4. Specific guidance: {task['fix_hint']}
5. Rollback rule: After {cfg.max_retries} failed Gatekeeper retries, roll back cleanly and stop for human review.

## Exact Verification Commands
```bash
python3 agents/carevoice_maintainer/orchestrator.py --mode audit --skip-ai-smoke
```
Or run directly:
- `PYTHONPATH=.:backend pytest -q`
- `npm --prefix frontend test`
- `npm --prefix frontend run build`
"""


def _default_healthy_task() -> dict[str, Any]:
    return {
        "id": "OPT-HEALTHY-MAINT",
        "priority": "P3",
        "category": "optimization",
        "title": "Routine hygiene check — stack healthy; optionally evaluate multilingual RAG embeddings",
        "evidence": "All P0/P1/P2 inspector and QA gates are currently green.",
        "files": [".env.example", "backend/app/services/rag_service.py"],
        "fix_hint": "Keep code clean; when RAM headroom allows, benchmark switching hash embeddings to embeddinggemma:300m-qat-q4_0 sequentially (OLLAMA_MAX_LOADED_MODELS=1).",
    }


def run_prompt_architect(
    cfg: MaintainerConfig,
    inspector_data: dict[str, Any],
    qa_data: dict[str, Any],
) -> dict[str, Any]:
    """Deduplicate findings, rank P0>P1>P2>P3, write queue specs + NEXT_PROMPT.md."""
    cfg.ensure_dirs()
    now = datetime.now(timezone.utc).isoformat()
    previously_fixed, failed_attempts = _load_history_signals(cfg)

    raw_findings: list[dict[str, Any]] = [
        *(inspector_data.get("findings") or []),
        *(qa_data.get("findings") or []),
    ]
    deduped: dict[str, dict[str, Any]] = {}
    for item in raw_findings:
        fid = str(item.get("id") or _slugify(item.get("title", "finding")))
        prio = item.get("priority", "P3")
        if prio not in PRIORITY_ORDER:
            prio = "P3"
        prev = deduped.get(fid)
        if prev is None or PRIORITY_ORDER[prio] < PRIORITY_ORDER[prev["priority"]]:
            is_reg = fid in previously_fixed
            prior_fails = failed_attempts.get(fid, 0)
            needs_human = prior_fails >= max(1, cfg.max_retries)
            status = "advisory" if prio == "P3" else ("needs_human_review" if needs_human else "queued")
            deduped[fid] = {
                "id": fid,
                "priority": prio,
                "category": str(item.get("category") or "general"),
                "title": str(item.get("title") or fid),
                "evidence": redact_secrets(str(item.get("evidence") or "See latest inspector/QA reports.")),
                "allowed_files": list(item.get("files") or ["backend/app/", "frontend/src/"]),
                "fix_hint": str(item.get("fix_hint") or "Apply minimal safe fix and verify."),
                "generated_at": now,
                "is_regression": is_reg,
                "prior_failed_attempts": prior_fails,
                "needs_human_review": needs_human,
                "status": status,
            }

    tasks = sorted(
        deduped.values(),
        key=lambda t: (PRIORITY_ORDER.get(t["priority"], 9), t["id"]),
    )
    if not tasks:
        fallback = _default_healthy_task()
        tasks = [{
            "id": fallback["id"],
            "priority": fallback["priority"],
            "category": fallback["category"],
            "title": fallback["title"],
            "evidence": fallback["evidence"],
            "allowed_files": fallback["files"],
            "fix_hint": fallback["fix_hint"],
            "generated_at": now,
            "status": "advisory",
        }]

    # Clear old generated queue specs before writing the fresh prioritized backlog
    for old in cfg.queue_dir.glob("*"):
        if old.is_file() and old.suffix in {".md", ".json"}:
            old.unlink()

    written_files: list[str] = []
    for idx, task in enumerate(tasks, 1):
        fname = f"{task['priority']}-{idx:03d}-{_slugify(task['id'])}"
        json_path = cfg.queue_dir / f"{fname}.json"
        md_path = cfg.queue_dir / f"{fname}.md"
        json_path.write_text(json.dumps(task, indent=2), encoding="utf-8")
        md_path.write_text(_render_task_markdown(task, cfg), encoding="utf-8")
        written_files.append(md_path.name)

    top_task = tasks[0]
    backlog_lines = "\n".join(
        f"| `{t['priority']}` | `{t['id']}` | {t['category']} | {t['title']} |"
        for t in tasks[:15]
    )
    next_prompt = f"""# CareVoice Next Best Autonomous Prompt

Generated at `{now}` from `inspector_latest.json` + `qa_latest.json`.

{_render_task_markdown(top_task, cfg)}

---

## Full Prioritized Queue ({len(tasks)} item(s))

| Priority | ID | Category | Title |
| :--- | :--- | :--- | :--- |
{backlog_lines}
"""
    cfg.next_prompt_path.write_text(next_prompt, encoding="utf-8")
    return {
        "agent": "prompt_architect",
        "timestamp": now,
        "total_tasks": len(tasks),
        "counts_by_priority": {p: sum(1 for t in tasks if t["priority"] == p) for p in ("P0", "P1", "P2", "P3")},
        "top_task": top_task,
        "queue_files": written_files,
        "next_prompt_path": str(cfg.next_prompt_path),
    }
