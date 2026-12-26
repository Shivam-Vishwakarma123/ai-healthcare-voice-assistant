# CareVoice Autonomous Maintainer & Optimizer Agent Suite

A bounded, safety-first, stdlib-first 5-agent suite built natively for CareVoice Health (zero LangChain/CrewAI bloat).

## Agents
1. **`inspector_agent.py`** — Non-destructive diagnostics: Docker services, `/api/v1/health/ready`, `/api/v1/assistant/health`, `alembic check`, Vite `dist/` chunk sizes, god-files, hardcoded CSS hex literals, route-prefix mismatches, EN/HI nav keys, and RAM/GPU telemetry.
2. **`qa_verifier_agent.py`** — Sequential RAM-guarded QA runner: `pytest -q`, `npm --prefix frontend test`, `npm --prefix frontend run build`, Playwright multi-device audit wrapper, and optional local AI smoke benchmark.
3. **`prompt_architect_agent.py`** — Deduplicates findings, ranks strictly `P0 > P1 > P2 > P3`, writes executable prompt specs to `queue/`, and regenerates `NEXT_PROMPT.md`.
4. **`builder_agent.py`** — Creates isolated `auto-agent/YYYYMMDD-HHMM-<slug>` branches from `dev` and validates unified diffs against `constitution.py` BEFORE applying (via optional `AGENT_EXECUTOR_CMD`, or leaves `NEXT_PROMPT.md` ready for Antigravity Automations).
5. **`gatekeeper_agent.py`** — Runs secret-leak scan + blast-radius cap + full regression suite; commits on `auto-agent/...` on PASS or automatically rolls back on FAIL; writes `reports/LATEST_REPORT.md` and appends `reports/run_history.jsonl`.

## CLI Usage
```bash
# Status check (queue, pause flag, auto-agent branches)
python3 agents/carevoice_maintainer/orchestrator.py --status

# Read-only health + QA scorecard -> reports/LATEST_REPORT.md
python3 agents/carevoice_maintainer/orchestrator.py --mode audit

# Audit + generate prioritized queue/ and NEXT_PROMPT.md
python3 agents/carevoice_maintainer/orchestrator.py --mode plan

# Execute 1 bounded cycle on isolated auto-agent/... branch (requires clean tree)
python3 agents/carevoice_maintainer/orchestrator.py --mode fix-one

# Bounded multi-cycle self-improvement loop (max 3 cycles)
python3 agents/carevoice_maintainer/orchestrator.py --mode loop --max-cycles 3
```

## Instant Kill-Switch
```bash
# Pause ALL autonomous agents immediately
touch agents/carevoice_maintainer/PAUSE

# Resume
rm agents/carevoice_maintainer/PAUSE
```

## Reviewing & Merging an `auto-agent/...` Branch Safely
```bash
git log --oneline dev..auto-agent/<branch>
git diff dev...auto-agent/<branch>
# Only after human review:
git checkout dev && git merge --no-ff auto-agent/<branch>
```

## Optional Disabled-by-Default Systemd User Timer
These templates are **NOT enabled automatically**. To opt in manually:
```bash
mkdir -p ~/.config/systemd/user
cp agents/carevoice_maintainer/systemd/carevoice-maintainer.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now carevoice-maintainer.timer
```
To disable: `systemctl --user disable --now carevoice-maintainer.timer`.

## Antigravity Automations Integration
1. `.agent/rules/carevoice-constitution.md` loads permanently in every Antigravity session.
2. Paste `.agent/workflows/autonomous-audit-and-improve.md` into the **Automations** tab for bounded scheduled self-improvement, or `.agent/workflows/scheduled-health-guard.md` for read-only daily checks.
