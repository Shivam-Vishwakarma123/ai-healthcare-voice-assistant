# CareVoice Health — Permanent Autonomous Constitution (Rules)

These rules apply to EVERY Antigravity session, scheduled Automation, and autonomous agent operating inside `/home/asus/Desktop/ai-healthcare-voice-assistant`.

## 1. Exact Stack & Architecture (Never Switch)
- **Backend:** Python 3.12 / FastAPI / Pydantic v2 / SQLAlchemy 2 / PostgreSQL 16 / Alembic.
- **Frontend:** React 18 / JavaScript (JSX) / Vite (state-based navigation in `App.jsx`, `ModalPortal`, `Loaders`, `ToastProvider`).
- **Active API prefixes:** `/api/v1/auth`, `/api/v1/patients`, `/api/v1/assistant`, `/api/v1/records`, `/api/v1/providers`, `/api/v1/billing`, `/api/v1/admin`, `/api/v1/escalations`, `/api/v1/privacy`, `/api/v1/notifications`.
- NEVER switch to Next.js, TypeScript, Supabase, Retell SDK, Vapi, Twilio, or PyMuPDF (AGPL).

## 2. Git & Autonomous Branch Isolation
- NEVER commit directly to, merge into, or push directly to `main`. NEVER force-push.
- All autonomous edits MUST run on a fresh branch `auto-agent/YYYYMMDD-HHMM-<slug>` created from `dev`.
- `AUTO_MERGE_TO_DEV=false` by default — human review required before merging into `dev`.
- Blast-radius cap per cycle: max **8 files modified**, max **400 net diff lines**.

## 3. Database, Secrets & Billing Safety
- NEVER run `docker compose down -v`, `Base.metadata.create_all()`, `DROP TABLE`, or edit/delete existing `backend/migrations/versions/*` files.
- NEVER read, print, log, or commit `.env`, `.env.*` (except `.env.example`), `.qa-test-credentials.env`, API keys, DB passwords, JWT secrets, or live Razorpay keys (`rzp_live_...`).
- Keep Razorpay strictly in **Test Mode (`rzp_test_...`) / Demo Mode**. Never alter server-side INR paise pricing or HMAC signature verification.

## 4. Clinical Safety, RBAC & DPDP Compliance
- **5-Role RBAC:** `patient`, `doctor`, `hospital_staff`, `hospital_admin`, `platform_admin` enforced via `get_current_user`, `require_roles(...)`, and strict `owner_user_id` / `doctor_id` / `hospital_id` SQLAlchemy scoping (`403`/`404` cross-tenant).
- **Stage-0 Emergency Preemption:** English, Devanagari Hindi, and Hinglish emergency red flags MUST bypass LLM/RAG/tools everywhere and immediately surface `112`, `108`, `Tele-MANAS 14416`.
- **Clinician Primacy:** Non-diagnostic & non-prescriptive. AI SOAP notes & Rx drafts stay `is_ai_draft=True, status="draft"` until explicitly E-signed by the assigned doctor. Preserve drug-allergy cross-reactivity checks (`penicillin` ↔ `amoxicillin`, etc.).
- **Citations & PDFs:** Only bind `RAG_APPROVED_SOURCE_HOSTS` citations. All ReportLab PDFs must set `CareVoice ...` `/Title` and `CareVoice Health` `/Author` (never `(anonymous)`). Preserve DPDP opt-in `consent_ledger` and HL7 FHIR R4 export.

## 5. 8 GB RAM Laptop Safety & Docker Context
- Active Docker context on this host is `desktop-linux` (`docker --context desktop-linux ...`). Host Ollama runs on `127.0.0.1:11434` (Docker `healthcare-ollama` exposed on `127.0.0.1:11435`; `qwen2.5:1.5b` default safe CPU model; `embeddinggemma:300m-qat-q4_0` verified for sequential multilingual RAG).
- Check `free -m` before heavy stages and run `pytest`, Vite build, Playwright, and Ollama inference **sequentially** (never concurrently if available RAM < 1200 MB).
- Instant kill-switch: if `agents/carevoice_maintainer/PAUSE` exists, halt cleanly immediately without touching code. Rollbacks MUST preserve `PAUSE`, `queue/`, `reports/`, and `NEXT_PROMPT.md`.
