# Autonomous Audit & Improve Workflow (Turnkey Antigravity Automation Prompt)

Copy-paste this workflow into Antigravity's **Automations** tab (or invoke directly in chat):

1. Check the kill-switch first: if `agents/carevoice_maintainer/PAUSE` exists, stop immediately and report `PAUSED`.
2. Respect `.agent/rules/carevoice-constitution.md` strictly (never touch `main`, `.env*`, existing migrations, or live payment keys; max 8 files / 400 net diff lines).
3. Run the planner cycle:
   ```bash
   python3 agents/carevoice_maintainer/orchestrator.py --mode plan
   ```
4. Read `agents/carevoice_maintainer/NEXT_PROMPT.md` and `agents/carevoice_maintainer/reports/LATEST_REPORT.md`.
5. If the top task is `P3 / advisory` and no `P0`/`P1`/`P2` issues exist, stop and summarize the healthy scorecard — do not invent unnecessary churn.
6. If a `P0`, `P1`, or `P2` task exists:
   - Verify the working tree is clean, then create `auto-agent/YYYYMMDD-HHMM-<slug>` from `dev` (never `main`).
   - Execute the minimal surgical fix described in `NEXT_PROMPT.md`.
   - Run Gatekeeper verification (`pytest -q`, `npm --prefix frontend test`, `npm --prefix frontend run build`, `alembic check`, and Playwright audit if UI changed).
   - If ALL checks pass and diff + untracked files pass secret-leak + blast-radius caps, commit cleanly on the `auto-agent/...` branch and update `agents/carevoice_maintainer/reports/LATEST_REPORT.md` + `run_history.jsonl`.
   - If any check fails after 2 retries, roll back cleanly (`git reset --hard HEAD` while preserving `PAUSE`, `queue/`, `reports/`, and `NEXT_PROMPT.md`), leave the tree spotless, and write the diagnostic trace into `NEXT_PROMPT.md` for human review.
7. Output a concise summary containing: branch name, task fixed/deferred, before/after test counts, and exact diff summary. Never merge into `dev` or `main` automatically.
