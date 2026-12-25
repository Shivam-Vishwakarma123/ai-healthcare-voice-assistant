# CareVoice Health — AI Healthcare Voice Assistant & Patient Portal

CareVoice Health is a full-stack healthcare portal and AI health-education platform built for **patients, doctors, hospital staff, and administrators**. It brings together **deterministic emergency triage**, a **bilingual (English / Hindi) AI voice & text assistant**, **verified doctor discovery and atomic IST appointment booking**, **Razorpay-ready billing**, **longitudinal clinical health records**, and **server-enforced 5-role security** — all runnable locally in minutes with Docker Compose.

[![React 18](https://img.shields.io/badge/React-18.3-20232A?logo=react&logoColor=61DAFB)](./frontend/package.json)
[![Vite 6](https://img.shields.io/badge/Vite-6.0-646CFF?logo=vite&logoColor=white)](./frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](./backend/requirements.txt)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](./backend/Dockerfile)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](./docker-compose.yml)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](./docker-compose.yml)
[![Razorpay](https://img.shields.io/badge/Billing-Razorpay-0C2451?logo=razorpay&logoColor=3395FF)](./docs/PAYMENT_SETUP.md)

> **Medical Safety & Privacy Notice:** CareVoice Health is a healthcare portal and **AI health-education platform** — it is **not** a certified medical device, is **not** clinically validated, and is **not** certified for HIPAA, India's DPDP Act, or any healthcare/privacy regulation. It **does not diagnose medical conditions or prescribe medications**. Use **synthetic data only** in development and testing (never enter real patient records or live card details). For urgent emergencies in India, call **`112`** (National Emergency), **`108`** (Ambulance), or **`14416`** (Tele-MANAS Mental Health Crisis Helpline) immediately.

---

## Table of Contents

1. [System Architecture at a Glance](#system-architecture-at-a-glance)
2. [All 5 User Roles & How They Connect](#all-5-user-roles--how-they-connect)
3. [End-to-End Website Flows](#end-to-end-website-flows)
4. [Security & Privacy Highlights](#security--privacy-highlights)
5. [Tech Stack & Project Structure](#tech-stack--project-structure)
6. [Quick Start — Run Locally in 3 Minutes](#quick-start--run-locally-in-3-minutes)
7. [Key Environment Variables](#key-environment-variables)
8. [Running Tests & Verification](#running-tests--verification)
9. [Deployment Overview & Documentation Index](#deployment-overview--documentation-index)

---

## System Architecture at a Glance

```mermaid
flowchart LR
    FE["React 18 + Vite Frontend<br/>EN / HI • Light / Dark / System • Responsive"]
    API["FastAPI Backend<br/>/api/v1 • Auth, RBAC & Security Headers"]
    DB["PostgreSQL 16<br/>SQLAlchemy 2 + Alembic Migrations"]
    AI["Ollama / Cloud LLM<br/>OpenAI-Compatible API + Optional STT"]
    PAY["Razorpay API<br/>Hosted Checkout • Webhooks • Refunds"]
    MSG["Optional SMTP / SMS<br/>Password Reset & Sign-In Reminders"]

    FE -->|"HTTPS / REST + Bearer JWT"| API
    API -->|"Parameterized Queries"| DB
    API -->|"Sanitized / PII-Scrubbed Prompts"| AI
    API -->|"Orders • HMAC Verify • Refunds"| PAY
    API -.->|"Generic Alerts Only"| MSG
```

- **State-based SPA:** The frontend (`frontend/src/App.jsx`) renders role-guarded views with bilingual English/Hindi toggles, Light/Dark/System themes, and responsive layouts.
- **Modular FastAPI monolith:** All routes mount under `/api/v1` (`auth`, `patients`, `assistant`, `records`, `providers`, `billing`, `admin`, `escalations`, `privacy`, `notifications`).
- **Auto-migrating database:** Alembic runs `alembic upgrade head` automatically before the backend container serves traffic.
- **Graceful AI degradation:** Emergency triage works 100% deterministically even when Ollama or a cloud LLM is offline.

---

## All 5 User Roles & How They Connect

CareVoice uses strict server-side multi-tenant role-based access control (RBAC) mirrored in the frontend (`frontend/src/services/roleAccess.js`).

```mermaid
flowchart TD
    PA["platform_admin<br/>Verifies hospitals & doctors • Platform overview"]
    HA["hospital_admin<br/>Manages own hospital, doctors & refunds"]
    DOC["doctor<br/>IST schedules • Ambient Scribe • SOAP & Rx E-Sign"]
    STF["hospital_staff<br/>Reception queue • Appointments • Invoicing"]
    PAT["patient<br/>Triage • AI Assistant • Booking • Pay • Records"]

    PA -->|"Approves & provisions"| HA
    HA -->|"Onboards & assigns"| DOC
    HA -->|"Manages clinic staff"| STF
    DOC -->|"Consults & E-signs care"| PAT
    STF -->|"Confirms & bills visits"| PAT
```

| Role | Primary Purpose | What They Can Do (Workspace Views) | Access Boundary (Isolation Scope) |
| --- | --- | --- | --- |
| **`patient`** | Self-service care, health education & records | `Overview`, `Find care`, `Appointments`, `Health records` (12 tabs), `Symptom check`, `CareVoice assistant`, `Health profile`, `DPDP Privacy`, `Notifications`, `Billing` | Strictly own account, own profile, own appointments, own finalized records, and own invoices/payments |
| **`doctor`** | Clinical documentation, scheduling & prescribing | `Provider dashboard`, `Doctor workspace` (8 tabs), `Appointments`, `Notifications` | Strictly assigned patient encounters, own schedules, and own hospital tenant; drafts stay hidden from patients until signed |
| **`hospital_staff`** | Front-desk coordination & billing operations | `Provider dashboard`, `Appointments`, `Billing`, `Find care`, `Notifications` | Strictly assigned hospital tenant; can confirm visits and issue invoices, but cannot view private clinical records or administer users |
| **`hospital_admin`** | Single-hospital administration & oversight | `Provider dashboard`, `Administration`, `Appointments`, `Billing`, `Notifications` | Strictly assigned hospital tenant; manages hospital profile, clinician profiles, doctor logins, staff activation, and refund reviews |
| **`platform_admin`** | Network governance & verification | `Provider dashboard` (with verification review queue), `Administration`, `Billing`, `Notifications` | Cross-tenant oversight; verifies hospitals, doctors, and qualifications, creates privileged accounts, and reviews audit/aggregate metrics |

---

## End-to-End Website Flows

### Flow 1: Authentication & Session Flow

Public registration can **only** create `patient` accounts. Privileged roles are provisioned through the one-time setup flow or by an administrator.

1. **First-time Platform Admin setup (`/setup/administrator`):** Set `ADMIN_BOOTSTRAP_TOKEN` in `.env` (minimum 32 random chars). The endpoint is database-locked (`admin_bootstrap_state`), succeeds **once**, and closes permanently after the first admin exists.
2. **Public signup / login (`/api/v1/auth/register`, `/api/v1/auth/login`):** Passwords are hashed with **Argon2id** (`pwdlib[argon2]`). Login accepts email or username and enforces per-IP/account rate limiting.
3. **Revocable JWT sessions:** Each login creates a DB row in `auth_sessions` and returns a short-lived **HS256 JWT** containing the session `jti` (default `20` minutes). Every protected API request verifies both the JWT signature and that the DB session is active and not revoked.
4. **Logout & Password Reset:** `POST /api/v1/auth/logout` revokes the current session. Password reset (`/auth/password-reset/request` → `/confirm`) stores only hashed one-time tokens in `password_reset_tokens` (sent via SMTP) and revokes **all** active sessions on success.

```mermaid
sequenceDiagram
    participant U as User Browser
    participant API as FastAPI /api/v1/auth
    participant DB as PostgreSQL

    U->>API: POST /register (patient only) or /login
    API->>DB: Verify Argon2id hash + create auth_sessions row
    DB-->>API: session jti
    API-->>U: Short-lived HS256 JWT (sub, role, jti, exp)
    U->>API: Protected request + Authorization Bearer JWT
    API->>DB: Verify session is active & not revoked
    U->>API: POST /logout (or password reset confirm)
    API->>DB: Mark auth_sessions.revoked_at (invalidates JWT immediately)
```

---

### Flow 2: Symptom Check vs. CareVoice AI Voice Assistant Flow

CareVoice intentionally **separates** instant deterministic emergency screening from generative AI health education:

| Path | Endpoint | Uses LLM? | Best For |
| --- | --- | --- | --- |
| **Symptom Check** | `POST /api/v1/assistant/triage` | **No (Zero-LLM)** | Fast rule-based red-flag screening in **English, Hindi & Hinglish**. Always available offline. Escalates acute flags to **`112` / `108` / `Tele-MANAS 14416`**, then offers 1-click handoff to the AI Assistant or verified doctor search. |
| **CareVoice AI Voice Assistant** | `POST /api/v1/assistant/chat` | **Yes (Ollama / Cloud LLM)** | Voice or text educational guidance grounded in curated public-health documents, with optional saved consultation history and doctor suggestions. |

**Step-by-step AI Assistant (`/api/v1/assistant/chat`) pipeline:**
1. **Voice / text input:** Optional audio goes through `POST /api/v1/assistant/speech-to-text` (browser Web Speech API, OpenAI-compatible transcription, or IndicConformer adapter). Users always review transcripts before sending.
2. **Rate limit & DPDP opt-in consent:** Requests are rate-limited (25 messages/minute per user). Chat history is saved to `assistant_conversations` / `assistant_messages` **only** when `consent_to_store` is explicitly enabled.
3. **Stage-0 emergency bypass:** `evaluate_triage()` runs **before** any LLM call; emergencies or safety blocks return immediate helpline instructions (`112`, `108`, `Tele-MANAS 14416`) without touching the model.
4. **Input guards:** Rejects unintelligible input, blocks personal prescription/dosage requests, sanitizes prompt-injection attempts, and **scrubs direct PII/PHI** (Aadhaar, PAN, card, phone, email) via `scrub_phi_for_llm()` whenever using a non-local/cloud provider.
5. **Hybrid RAG + authorized context:** Searches ingested approved public-health sources (`knowledge_documents` / `knowledge_chunks`, e.g. `who.int`, `mohfw.gov.in`, `medlineplus.gov`, `nhs.uk`, `cdc.gov`, `nih.gov`) and adds strictly owner-scoped read-only patient context via `PatientContextService`.
6. **Structured LLM call & safety check:** Calls Ollama (default) or an OpenAI-compatible endpoint with bounded timeouts, retries, and circuit breaker; enforces Pydantic structured JSON output (`AssistantAnswer`) and validates responses against diagnosis claims, dosage advice, unsafe URLs, and fabricated citations.

```mermaid
flowchart TD
    IN["Voice / Text Input<br/>(Review transcript before send)"] --> T{"Stage-0 Deterministic Triage<br/>EN / HI / Hinglish (Zero-LLM)"}
    T -->|"Red flag / Crisis"| EM["Instant Helpline Escalation<br/>112 • 108 • Tele-MANAS 14416"]
    T -->|"Routine / Safe"| G{"Personal Rx / Dosage<br/>or Prompt Injection?"}
    G -->|"Yes"| REF["Safe Refusal + Advise Clinician"]
    G -->|"No"| SAN["Sanitize + Scrub PII<br/>(if non-local/cloud LLM)"]
    SAN --> RAG["Hybrid RAG Retrieval<br/>WHO • MoHFW • MedlinePlus • NHS • CDC"]
    RAG --> LLM["Ollama / Cloud LLM<br/>Structured JSON Output"]
    LLM --> VAL["Pydantic + Safety Filter<br/>& Citation Binding"]
    VAL --> SAVE{"DPDP Opt-In<br/>consent_to_store?"}
    SAVE -->|"Yes"| DB["Save to assistant_conversations"]
    SAVE -->|"No"| OUT["Return Ephemeral Reply"]
```

---

### Flow 3: Find Care & Atomic Appointment Booking Flow

1. **Verified directory search:** `GET /api/v1/providers/hospitals` and `/doctors` return **only** verified, active providers with qualifications, specialties, languages, fees, and consultation types.
2. **Weighted doctor recommendations:** `POST /api/v1/providers/recommendations` ranks verified doctors using configurable deterministic weights — specialty (`0.55`), city (`0.20`), language (`0.15`), and consultation type (`0.10`) — with transparent match reasons.
3. **Real-time IST slots:** `GET /api/v1/providers/doctors/{id}/available-slots?day=YYYY-MM-DD` computes open future **30-minute slots in `Asia/Kolkata` (IST)** from recurring `doctor_schedules`, excluding occupied `appointment_slot_locks`.
4. **Atomic, race-safe booking:** `POST /api/v1/providers/appointments` requires an **`Idempotency-Key`** header (stored per actor in `appointment_commands`). Inside a single DB transaction, it creates the `appointments` row, claims unique slot locks in `appointment_slot_locks`, and logs an `appointment_events` audit entry. Concurrent double-bookings cleanly fail with **`409 Conflict`**.
5. **Lifecycle management:** Authorized participants can **Confirm**, **Reschedule** (also requires `Idempotency-Key`, swaps locks atomically), or **Cancel** (releases slot locks so the slot becomes available again).

```mermaid
sequenceDiagram
    participant P as Patient
    participant API as FastAPI /api/v1/providers
    participant DB as PostgreSQL

    P->>API: Search verified doctors / get recommendations
    API->>DB: Query active, verified hospitals & doctors
    P->>API: GET /doctors/{id}/available-slots?day=YYYY-MM-DD
    API->>DB: Read doctor_schedules minus appointment_slot_locks (IST)
    P->>API: POST /appointments + Idempotency-Key header
    API->>DB: BEGIN — check appointment_commands, insert appointment, slot_lock & event
    alt Slot already taken
        DB-->>API: Unique lock violation
        API-->>P: 409 Conflict (choose another slot)
    else Slot available
        DB-->>API: COMMIT
        API-->>P: 201 Created (Appointment + IST slot details)
    end
```

---

### Flow 4: Billing & Razorpay Payment Flow

1. **Server-priced invoices (INR paise):** Clinic staff (`POST /api/v1/billing/invoices`) or a patient choosing **Pay Now** (`POST /api/v1/billing/appointments/{id}/invoice`) creates an invoice priced strictly from the doctor's stored `fee_minor` on the server — client-supplied amounts are never trusted for appointment invoices, and duplicate appointment invoices are blocked.
2. **Checkout modes:**
   - **`PAYMENT_MODE=test` (default for local dev/test):** Uses Razorpay **Test Mode** hosted Checkout (`rzp_test_*` keys).
   - **`PAYMENT_MODE=live` (required for production):** Uses real Razorpay hosted Checkout with production credentials. *(The billing routes also contain `demo` simulation endpoints, `/api/v1/billing/demo/complete`, though `backend/app/core/config.py` enforces `test` in `development`/`test` and `live` in `production`.)*
3. **Server-side verification:** `POST /api/v1/billing/verify` validates the **HMAC SHA-256** Razorpay checkout signature and queries Razorpay's API to confirm payment capture before marking the invoice paid.
4. **Idempotent webhooks:** `POST /api/v1/billing/webhooks/razorpay` verifies the webhook signature against the raw request body and records processed event IDs in `payment_webhook_events` so duplicate deliveries are safely ignored and conflicting payloads rejected.
5. **Refunds (`manual_review` default):** Cancelling an appointment does **not** auto-refund. Hospital/platform admins review and submit refund requests (`POST /api/v1/billing/refunds`) tracked in `payment_refunds` (or disable them with `APPOINTMENT_REFUND_POLICY=no_refunds`). ReportLab generates downloadable invoice and receipt PDFs.

```mermaid
flowchart LR
    INV["Create Invoice<br/>Server-priced INR paise<br/>from doctor.fee_minor"] --> CHK["POST /billing/checkout<br/>Razorpay Order Created"]
    CHK --> HOS["Razorpay Hosted Checkout<br/>(Cards / UPI in Dashboard)"]
    HOS --> VER["POST /billing/verify<br/>HMAC SHA-256 + Capture Check"]
    HOS -.->|"Async events"| WH["POST /billing/webhooks/razorpay<br/>Raw-body HMAC + Idempotent Ledger"]
    VER --> PAID["Invoice Paid<br/>PDF Receipt Download"]
    WH --> PAID
    PAID --> REF["Optional Admin Refund<br/>APPOINTMENT_REFUND_POLICY=manual_review"]
```

---

### Flow 5: Doctor Workspace & Longitudinal Health Records Flow

1. **Patient uploads & baseline context:** Patients upload lab/diagnostic files (PDF, PNG, JPEG, WEBP — validated via **binary magic bytes**, not file extension) and log allergies and vitals under `/api/v1/records`.
2. **8-tab Doctor Workspace (`frontend/src/components/DoctorWorkspace.jsx`):** Assigned doctors see a **sticky active-allergy alert banner** plus 8 tabs:
   - `Clinician Overview` • `Assigned Patients` • `Ambient Scribe` • `Clinical Notes` • `Protocol Monitor` • `Prescription Builder` • `AI Assessment Inbox` • `Patient Longitudinal History`
3. **AI-assisted drafting & drug-allergy checks:** Doctors generate SOAP notes (`POST /records/ambient-scribe/draft`, `/notes/ai-draft`) and digital prescription drafts (`/prescriptions/ai-draft`) with automated drug-allergy cross-reactivity screening (`/prescriptions/validate`) covering major drug classes such as penicillins, NSAIDs, and related allergens.
4. **Draft vs. Finalized visibility gate:** AI drafts and unsigned clinical notes/prescriptions remain **hidden from patients** until the doctor clicks **Finalize & E-Sign** (`POST /records/.../finalize`), marking them finalized and recorded with provenance.
5. **12-tab Patient Health Records (`frontend/src/components/PatientHealthRecords.jsx`):** Patients explore `Health Timeline`, `AI Reports`, `AI Conversations`, `Prescriptions`, `Doctor Notes`, `Lab & Diagnostic Reports`, `Vitals & Protocols`, `Conditions & Allergies`, `Invoices & Receipts`, `Care Guides (EN/HI)`, `Care Team`, and `DPDP Privacy`.
6. **PDF downloads & HL7 FHIR R4 export:** ReportLab streams downloadable PDFs (health summary, prescriptions, clinical notes, medical reports, lab summaries, appointment confirmations, invoices, receipts), and `GET /api/v1/records/fhir/export` exports an **HL7 FHIR R4 JSON Bundle**.

```mermaid
flowchart LR
    PTU["Patient<br/>Uploads Labs & Logs Allergies"] --> DW["Doctor Workspace (8 tabs)<br/>Allergy Banner • AI Inbox • Ambient Scribe"]
    DW --> DRF["AI SOAP Note & Rx Draft<br/>+ Drug-Allergy Screening"]
    DRF -->|"Hidden from patient<br/>until signed"| SIGN["Doctor Clicks<br/>Finalize & E-Sign"]
    SIGN --> HR["Patient Health Records (12 tabs)<br/>Chronological Timeline"]
    HR --> EXP["ReportLab PDFs &<br/>HL7 FHIR R4 JSON Export"]
```

---

## Security & Privacy Highlights

- **5-Role Server-Enforced RBAC & Multi-Tenant Isolation:** Every backend route enforces role, record ownership, or hospital-tenant scoping; the frontend mirrors allowed pages in `roleAccess.js`.
- **Revocable DB-Backed JWT Sessions & Rate Limiting:** Short-lived HS256 JWTs backed by PostgreSQL `auth_sessions`, Argon2id password hashes, client IP/User-Agent HMAC fingerprint anomaly checks, and rate limiting on auth and AI endpoints. *(Note: rate limiting currently uses per-process memory — deploy a shared store like Redis before running multiple replicas.)*
- **Strict Input Validation & Safe SQL:** Pydantic v2 schemas enforce `extra="forbid"` across core payloads, and all database access uses parameterized SQLAlchemy 2 queries.
- **OWASP Security Headers & Body Limits:** `SecurityHeadersAndSizeMiddleware` (`backend/app/main.py`) sets `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `HSTS` (on HTTPS/production), `Cache-Control: no-store` on sensitive prefixes, `X-Request-ID` tracing, and a **12 MB** request body cap.
- **Upload Magic-Byte Validation & Confined Storage:** Uploaded documents (`PDF`, `PNG`, `JPEG`, `WEBP`) and audio (`WAV`, `WebM`, `OGG`, `FLAC`, `MP3`, `MP4/M4A`) are verified by binary magic bytes (`backend/app/core/upload_security.py`) and written strictly to confined server paths with sanitized download filenames.
- **PII Scrubbing & Zero-LLM Emergency Bypass:** Direct identifiers (Aadhaar, PAN, card, phone, email) are scrubbed before non-local/cloud LLM requests; emergency triage always bypasses LLM calls.
- **DPDP Privacy Center:** Patients manage explicit consent directives in `consent_ledger`, control `consent_to_store` per AI conversation, and delete individual or all saved conversations.
- **Sensitive-Key-Redacted Audit Logs:** Security-relevant actions write structured `audit_logs` rows (actor, hospital, action, resource, IP, user-agent) with sensitive keys (`password`, `token`, `secret`, `api_key`, `razorpay_signature`, `aadhaar`, `pan`, `card_number`, `cvv`) automatically redacted.

---

## Tech Stack & Project Structure

| Layer | Technologies |
| --- | --- |
| **Frontend** | React `18.3`, Vite `6.0`, vanilla CSS design system (Light / Dark / System), Web Speech API, Node built-in test runner (`node --test`) |
| **Backend** | Python `3.12`, FastAPI `0.115+`, Uvicorn, Pydantic Settings v2, `pwdlib[argon2]`, `python-jose`, `httpx`, ReportLab PDF streaming |
| **Database** | PostgreSQL `16`, SQLAlchemy `2.0`, Alembic migrations (auto-applied on startup) |
| **AI & Voice** | Ollama (`llama3.2:1b-instruct-q4_K_M` default local) or OpenAI-compatible cloud LLM, hybrid RAG (`knowledge_documents` / `knowledge_chunks`), configurable STT (`browser`, `openai_compatible`, `indicconformer`) |
| **Billing** | Razorpay Orders, hosted Checkout, HMAC SHA-256 verification, idempotent webhooks, manual-review refunds |
| **DevOps & Testing** | Docker & Docker Compose v2, Nginx `1.27` (prod frontend), multi-stage non-root backend (`Dockerfile.prod`), `pytest`, `node --test` |

```text
ai-healthcare-voice-assistant/
├── backend/
│   ├── app/
│   │   ├── auth/            # Argon2id hashing, HS256 JWT, auth_sessions, rate limiting
│   │   ├── controllers/     # Patient API coordination
│   │   ├── core/            # Settings, DB session, validators, upload magic-byte security
│   │   ├── models/          # SQLAlchemy entities (users, providers, clinical, billing, security)
│   │   ├── repositories/    # Persistence queries
│   │   ├── routes/          # 9 route modules (11 FastAPI routers under /api/v1)
│   │   ├── schemas/         # Strict Pydantic v2 schemas (extra="forbid")
│   │   ├── services/        # Triage, safety, RAG, LLM, STT, billing, PDF, FHIR, audit
│   │   ├── cli.py           # CLI: create-account, ingest-knowledge, seed-demo
│   │   ├── main.py          # App factory, security middleware, health endpoints
│   │   ├── seed_demo.py     # Idempotent dev-only synthetic data seeder
│   │   └── seed_rbac_test_accounts.py
│   ├── data/knowledge/      # Curated public-health manifest (10 WHO/MoHFW/MedlinePlus docs)
│   ├── migrations/          # Versioned Alembic database migrations
│   ├── scripts/             # Public-health ingestion script
│   ├── tests/               # pytest suites (RBAC, triage, billing, AI, workflows)
│   ├── Dockerfile           # Local dev image (python:3.12-slim)
│   └── Dockerfile.prod      # Multi-stage non-root production image
├── frontend/
│   ├── src/
│   │   ├── components/      # DoctorWorkspace, PatientHealthRecords, VoiceAssistant, Billing, etc.
│   │   ├── hooks/           # useAutoRefresh, useAnimatedNumber
│   │   ├── services/        # API client, roleAccess map, theme, Razorpay & appointment helpers
│   │   └── App.jsx          # Shell, auth modes, bilingual EN/HI toggle, role-guarded routing
│   ├── tests/               # 17 node --test suites
│   └── Dockerfile.prod      # Vite build + Nginx 1.27 static server
├── docs/                    # Verified engineering & setup documentation
├── docker-compose.yml       # Local development stack (db, backend, frontend, ollama, pgadmin)
├── compose.production.yaml  # Production-oriented Docker Compose stack
└── .env.example             # Safe environment template (never commit .env)
```

---

## Quick Start — Run Locally in 3 Minutes

### Prerequisites
- Docker & Docker Compose v2

### 1. Clone & configure `.env`
```bash
git clone https://github.com/Shivam-Vishwakarma123/ai-healthcare-voice-assistant.git
cd ai-healthcare-voice-assistant
cp .env.example .env
```

Edit `.env` and replace the placeholder secrets with unique random values (keep `.env` private — never commit it):
- `POSTGRES_PASSWORD` (and matching URL-encoded password inside `DATABASE_URL`)
- `PGADMIN_DEFAULT_PASSWORD`
- `JWT_SECRET_KEY` (generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`)
- `ADMIN_BOOTSTRAP_TOKEN` (optional, for first-time web setup at `/setup/administrator` — generate with `openssl rand -hex 32`)

### 2. Start the full stack
```bash
docker compose up -d --build
```

### 3. Verify everything is healthy
- **Portal UI:** http://localhost:3000
- **Interactive API docs (Swagger):** http://localhost:8000/docs
- **Backend readiness check:** http://localhost:8000/api/v1/health/ready
- **pgAdmin (local DB UI):** http://localhost:5050

*(Optional)* Download the default local Ollama model once for offline AI chat:
```bash
docker compose exec ollama ollama pull llama3.2:1b-instruct-q4_K_M
```

### 4. *(Optional)* Seed demo data & ingest the RAG knowledge base
These commands are **development-only and idempotent** (they refuse non-dev `APP_ENV` values and never reset existing data):

```bash
# Ingest the 10 curated WHO, MoHFW & MedlinePlus knowledge documents
docker compose exec backend python -m app.cli ingest-knowledge

# Seed 3 fictional hospitals, 10 doctors, 20 patients, appointments, clinical records & invoices
docker compose exec backend python -m app.seed_demo
```

Verified demo login accounts created by `app.seed_demo` (development-only password: **`CareVoiceDemo2026!`**):

| Role | Example Email | Pattern |
| --- | --- | --- |
| **Patient** | `patient01@demo.carevoice.test` | `patient01` – `patient20` (20 accounts) |
| **Doctor** | `doctor01@demo.carevoice.test` | `doctor01` – `doctor10` (10 accounts) |
| **Hospital Admin** | `hospital-admin01@demo.carevoice.test` | `hospital-admin01` – `hospital-admin03` (3 accounts) |

*(Note: `app.seed_demo` does **not** create a `platform_admin` or `hospital_staff` login. Create your platform admin at `/setup/administrator`, or provision staff roles via `docker compose exec backend python -m app.cli create-account <email> --role <role> [--hospital-id ID] [--doctor-id ID]`.)*

Stop the stack without losing database data:
```bash
docker compose down
```

---

## Key Environment Variables

All defaults below come from `.env.example` (no real secrets included):

| Variable | Example / Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | Environment mode (`development`, `test`, or `production`). Production enforces strict secret, PostgreSQL, and `PAYMENT_MODE=live` checks. |
| `DATABASE_URL` | `postgresql+psycopg://user:pass@db:5432/healthcare_db` | PostgreSQL SQLAlchemy connection URL (URL-encode reserved chars in password). |
| `JWT_SECRET_KEY` | `<random-48+-char-secret>` | HS256 signing key for access tokens (min 32 random chars required in production). |
| `BACKEND_CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Comma-separated allowed browser origins for CORS & CSP `connect-src`. |
| `ADMIN_BOOTSTRAP_TOKEN` | *(empty)* | One-time token enabling initial Platform Admin creation at `/setup/administrator`. |
| `AI_PROVIDER` | `ollama` | LLM backend: `ollama` (local) or `openai_compatible` (hosted). Syncs with legacy `LLM_PROVIDER`. |
| `AI_MODEL` | `llama3.2:1b-instruct-q4_K_M` | Model name (e.g., local Llama 3.2 or hosted model). Syncs with legacy `LLM_MODEL`. |
| `AI_BASE_URL` | `http://ollama:11434/v1` | OpenAI-compatible base URL for chat completions. |
| `AI_API_KEY` | *(empty)* | API key for hosted LLM providers (leave empty for local Ollama). |
| `PAYMENT_MODE` | `test` | `test` (required in dev/test; Razorpay Test Mode) or `live` (required in production). |
| `APPOINTMENT_REFUND_POLICY` | `manual_review` | `manual_review` (admin-initiated refunds) or `no_refunds`. |
| `RAZORPAY_KEY_ID` | *(empty)* | Razorpay key ID (`rzp_test_...` in dev/test; public key sent to Checkout). |
| `RAZORPAY_KEY_SECRET` | *(empty)* | Razorpay backend-only secret key (never exposed to browser). |
| `RAZORPAY_WEBHOOK_SECRET` | *(empty)* | Secret used to verify raw-body HMAC signatures on `/api/v1/billing/webhooks/razorpay`. |
| `VITE_API_BASE_URL` | `http://localhost:8000/api/v1` | Backend API base URL consumed by the Vite frontend. |

---

## Running Tests & Verification

Run the automated test suites, migration checks, and production build directly via Docker Compose:

```bash
# Backend pytest suite
docker compose exec backend python -m pytest -q

# Verify Alembic migration revision & schema drift
docker compose exec backend alembic current
docker compose exec backend alembic check

# Frontend unit/invariant tests (node --test) and Vite production build
docker compose exec frontend npm test
docker compose exec frontend npm run build
```

> Or run locally outside Docker from `backend/` (`pytest -q`) and `frontend/` (`npm test && npm run build`). Payment gateway calls are mocked in tests. The JavaScript/JSX frontend currently has no configured lint or static type-check script.

---

## Deployment Overview & Documentation Index

- **Cloud Split Deployment:** Deploy `frontend/` to **Vercel** (set `VITE_API_BASE_URL` to your API URL), deploy `backend/` (`backend/Dockerfile.prod`) to **Render** (set `APP_ENV=production`, `PAYMENT_MODE=live`, `BACKEND_CORS_ORIGINS`, and strong secrets), and attach a managed **Neon PostgreSQL** database via `DATABASE_URL`.
- **Docker VPS Deployment:** Run [`compose.production.yaml`](./compose.production.yaml) behind a TLS reverse proxy. It isolates PostgreSQL, Ollama, and the multi-stage non-root FastAPI backend on an internal Docker network and serves the compiled React build via Nginx `1.27`. Never expose PostgreSQL, Ollama, or pgAdmin ports to the public internet.

### Documentation Index (`docs/`)

| Document | Contents |
| --- | --- |
| [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) | High-level runtime shape and module boundaries |
| [`docs/API_REFERENCE.md`](./docs/API_REFERENCE.md) | Detailed REST API endpoint reference |
| [`docs/PAYMENT_SETUP.md`](./docs/PAYMENT_SETUP.md) | Razorpay Test/Live setup, webhooks & refund configuration |
| [`docs/RUN_AND_DEBUG.md`](./docs/RUN_AND_DEBUG.md) | Local operation, troubleshooting & known limits |
| [`docs/deployment.md`](./docs/deployment.md) | Validation checks, DB backup commands & production-readiness gates |
| [`compose.production.yaml`](./compose.production.yaml) | Production-oriented Docker Compose stack |
| [`.env.example`](./.env.example) | Full environment variable template |
