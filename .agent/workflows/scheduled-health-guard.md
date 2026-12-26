# Scheduled Health Guard (Read-Only Daily / Hourly Check)

Lightweight read-only monitoring workflow safe to run on a schedule:

1. Check `agents/carevoice_maintainer/PAUSE`; stop cleanly if present.
2. Run read-only audit mode (zero file edits, zero branch creation):
   ```bash
   python3 agents/carevoice_maintainer/orchestrator.py --mode audit --skip-playwright
   ```
   (Drop `--skip-playwright` once daily when available RAM > 1200 MB.)
3. Read `agents/carevoice_maintainer/reports/LATEST_REPORT.md`.
4. Report strictly:
   - Docker/backend readiness & local AI/RAG health
   - `alembic check` schema drift status
   - `pytest` + `npm test` + Vite bundle size summary
   - Any new `P0`/`P1`/`P2` regressions requiring action.
