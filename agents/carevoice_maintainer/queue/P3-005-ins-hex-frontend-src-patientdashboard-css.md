# [P3] Hardcoded hex colors in frontend/src/patientDashboard.css (124 hits)

- **Task ID:** `INS-HEX-frontend_src_patientDashboard.css`
- **Category:** `design_tokens`
- **Priority:** `P3`
- **Status:** `advisory`
- **Generated:** `2026-12-26T17:17:13.262222+00:00`
- **Branch Rule:** Create `auto-agent/YYYYMMDD-HHMM-ins-hex-frontend-src-patientdashboard-css` from `dev` (never `main`).

## Root Cause Evidence
124 hex color literals outside token files (total files flagged: 2).

## Exact Allowed Files
- `frontend/src/patientDashboard.css`
- `frontend/src/healthcare.css`

## Non-Negotiable Guardrails
- NEVER commit, merge, or push directly to 'main'. NEVER force-push.
- All autonomous edits run on an isolated 'auto-agent/YYYYMMDD-HHMM-<slug>' branch from 'dev'.
- AUTO_MERGE_TO_DEV defaults to false; human review required before merging.
- NEVER touch .env, .env.*, .qa-test-credentials.env, or existing backend/migrations/versions/* files.
- NEVER run docker compose down -v, Base.metadata.create_all(), or DROP TABLE.
- NEVER print, log, or commit API keys, DB passwords, JWT secrets, or live Razorpay keys.
- Preserve exact stack: Python 3.12 / FastAPI / Pydantic v2 / SQLAlchemy 2 / PG16 / Alembic + React 18 / JSX / Vite.
- Preserve 5-role server-enforced RBAC and tenant scoping (403/404 cross-tenant).

## Step-by-Step Fix Instructions
1. Inspect the exact files listed above and confirm the root cause from live evidence.
2. Apply the minimal, bounded fix (max 8 files, max 400 diff lines).
3. Do NOT modify `.env*`, existing Alembic migrations, `constitution.py`, or weaken any RBAC/clinical safety assertion.
4. Specific guidance: Migrate hardcoded hex literals to unified --cv-* Light/Dark design tokens while preserving WCAG AA contrast.
5. Rollback rule: After 2 failed Gatekeeper retries, roll back cleanly and stop for human review.

## Exact Verification Commands
```bash
python3 agents/carevoice_maintainer/orchestrator.py --mode audit --skip-ai-smoke
```
Or run directly:
- `PYTHONPATH=.:backend pytest -q`
- `npm --prefix frontend test`
- `npm --prefix frontend run build`
