# TTPS-E — Clinical Exome Study Tracking System

**Group 1** · *Sistema de Seguimiento de Estudios de Exoma Clínico*

A full-stack web platform for managing the end-to-end lifecycle of clinical exome sequencing studies for lysosomal storage diseases (**Fabry**, **Pompe**, **Mucopolysaccharidosis type 1**, **Gaucher**, and **ASMD**). It coordinates physicians, patients, administrative staff, couriers, bioinformaticians, medical managers, and general administrators across clinical intake, billing and insurance authorization, appointment scheduling, domestic and international sample logistics, bioinformatics variant interpretation, PDF reporting, and immutable auditing.

---

## Table of Contents

- [Overview & Domain Model](#overview--domain-model)
- [User Roles](#user-roles)
- [Key Features](#key-features)
- [Study Lifecycle (14 States)](#study-lifecycle-14-states)
- [Tech Stack](#tech-stack)
- [Architecture & Project Structure](#architecture--project-structure)
- [External Integrations](#external-integrations)
- [Getting Started](#getting-started)
- [Environment Variables](#environment-variables)
- [CLI Commands & Scheduled Jobs](#cli-commands--scheduled-jobs)
- [Testing & Code Quality](#testing--code-quality)
- [Deployment](#deployment)
- [Documentation & Specs](#documentation--specs)
- [Authors](#authors)

---

## Overview & Domain Model

This project follows **Spec-Driven Development (SDD)** grounded in the domain glossary ([`.ai/2-Glosario_LEL.md`](.ai/2-Glosario_LEL.md)) and 43 workflow scenarios ([`.ai/3-Escenarios.md`](.ai/3-Escenarios.md)). All scenarios have approved technical specifications indexed in [`docs/specs/REGISTRY.md`](docs/specs/REGISTRY.md), backed by a 43-table PostgreSQL relational schema documented in [`docs/DER.md`](docs/DER.md).

> **Naming convention:** In accordance with project guidelines ([`AGENTS.md`](AGENTS.md)), domain models, study states, services, API payloads, and business identifiers in the codebase use Spanish terminology aligned with the LEL glossary.

---

## User Roles

| Role (`Rol`) | Description |
| :--- | :--- |
| `admin_general` | Registers administrative staff and medical managers; inspects the global audit trail. |
| `gerente_medico` | Manages pathologies, cardinal/secondary symptoms, and discount coupons; supervises clinical and audit records. |
| `medico` | Registers patients (symptoms, audio-transcribed medical history, family tree), orders studies, requests reanalyses, and reviews linked family studies and results. |
| `paciente` | Manages payments/installments or insurance appeals, books/cancels extraction appointments, tracks samples, authorizes physicians to view medical history, queries the chatbot, and downloads PDF results. |
| `administrativo` | Issues quotes, records health insurance authorizations/rejections, monitors patient installments, manages `SampleSet` batches and FedEx pickups, triggers resampling rollbacks, and uploads raw sequencing data. |
| `transportista` | Follows the daily optimized extraction route (*Orden del Día*), records sample pickups and deliveries to the central lab, and reports transit positions. |
| `bioinformatico` | Claims studies from a prioritized queue (urgent infantile Pompe first), queries genetic variants, and publishes diagnostic conclusions. |

---

## Key Features

- **Authentication & Device Security:** JWT authentication, mandatory initial password reset for newly created patients, password updates, and email-based verification codes when signing in from an unrecognized device.
- **Clinical Intake & Pedigree Linking:**
  - Standardized symptom capture with **SNOMED CT** autocomplete and validation against the suspected pathology (at least 1 cardinal symptom or 2 secondary symptoms).
  - Voice-dictated medical history transcription via an OpenAI-compatible Whisper API.
  - Family member registration, external pedigree (*familiograma*) PDF generation, and automatic bidirectional linking of related family studies.
  - Patient-controlled multi-physician read authorization over medical history.
- **Quoting, Health Insurance & Payments:**
  - Automated pricing (`USD 500` base for up to 5 genes + `USD 30` per additional gene).
  - Health insurance (*obra social*) coverage lookup, authorization/rejection tracking, and judicial appeal (*demanda*) PDF submission for reauthorization.
  - Private payments via **MercadoPago Checkout Pro** (single payment or installment plans) with HMAC-verified webhooks, stackable discount coupons (QR/code), an administrative installment monitoring dashboard, and overdue installment processing.
- **Appointments & No-Show Enforcement:**
  - Interactive **Leaflet** map to browse extraction centers and book or cancel 15-minute weekday slots (09:00–18:00, excluding holidays).
  - Automated delivery of extraction orders, informed consent forms, and reminders.
  - Automated daily no-show tracking: reaching 5 absences voids the payment/pending installments and returns the study to `Creado`.
- **Sample Logistics & International Shipping:**
  - Extraction confirmation intake, province-level daily route optimization (*Orden del Día*), and live sample tracking on a map.
  - Automatic grouping into 10-sample `SampleSet` batches—or immediate partial dispatch for **urgent Pompe** cases (patients under 4 months old).
  - Ministry of Health CSV generation and PDF export authorization, FedEx pickup scheduling, and no-cost resampling (`Remuestreo requerido`) if a sample arrives in Korea with insufficient/degraded DNA quality.
- **Bioinformatics, Reporting & VUS Follow-Up:**
  - Raw sequencing data upload, urgent Pompe prioritization, external variant classification (`patogenica`, `benigna`, `inocua`, `vus`), and PDF report generation (`fpdf2`).
  - Study reanalysis on additional genes using previously sequenced exome data.
  - Automatic 1-year re-evaluation scheduling and reminder alerts whenever a study concludes as **VUS** (*Variant of Uncertain Significance*).
- **Patient Chatbot & Immutable Audit Trail:**
  - Pathology Q&A chatbot for patients.
  - Append-only modification log (`registro_modificaciones`) recording actor, timestamp, field-level diffs, and reason for every change on `SampleSet`, `Paciente`, and `Estudio`.

---

## Study Lifecycle (14 States)

Every study moves through a controlled state machine defined by the `EstadoEstudio` enum:

| # | State (`EstadoEstudio`) | Meaning |
| :-: | :--- | :--- |
| 1 | `Creado` | Study created; awaiting private payment or insurance submission. |
| 2 | `Pendiente de autorizacion` | Submitted to health insurance; awaiting approval or rejection. |
| 3 | `Autorizado` | Approved by health insurance; ready for appointment booking. |
| 4 | `Rechazado` | Rejected by health insurance; eligible for judicial appeal or private payment. |
| 5 | `Turno sacado` | Extraction appointment booked at an extraction center. |
| 6 | `Lista para retirar` | Blood sample collected and ready for courier pickup. |
| 7 | `En camino al laboratorio central` | Sample in transit with the provincial courier. |
| 8 | `En laboratorio central` | Sample received at the central lab and added to a `SampleSet`. |
| 9 | `En espera de retiro` | `SampleSet` sealed (10 samples or urgent Pompe); awaiting FedEx pickup. |
| 10 | `En viaje a Corea` | Dispatched via FedEx to Korea for sequencing. |
| 11 | `En analisis por bioinformatica` | Raw sequencing data uploaded; queued for the bioinformatics team. |
| 12 | `En analisis de un bioinformatico` | Claimed by a bioinformatician for variant interpretation. |
| 13 | `Resultado cargado` | Diagnostic report and PDF result published (supports reanalysis and VUS follow-up). |
| 14 | `Remuestreo requerido` | Rolled back due to low sample quality in Korea; patient can rebook at no extra cost. |

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python >= 3.13, Poetry, Flask 3.1+, SQLAlchemy 2.0 (`flask-sqlalchemy-lite`), Marshmallow 4, PyJWT, `fpdf2`, `httpx`, `requests`, `psycopg[binary]`, Gunicorn |
| **Frontend** | React 19, Vite 8, React Router 7, Tailwind CSS 4, Leaflet |
| **Database & Storage** | PostgreSQL (Supabase-ready; SQLite in-memory default for quick local development/tests), Supabase Storage (with local disk fallback) |
| **Testing & Linting** | `pytest` (46 test suites), `ruff` (Python), `eslint` (JavaScript/React) |
| **Deployment & CI** | Docker, Render (`render.yaml`), GitHub Actions |

---

## Architecture & Project Structure

The backend enforces a strict layered architecture: **Routers** (`web/api`) → **Services** (`core/services`) → **Repositories** (`core/repos`) + **External Clients** (`clients`), keeping business logic out of HTTP handlers and ORM queries isolated in repositories.

```text
TTPS-E/
├── .ai/                         # Domain requirements, LEL glossary, 43 scenarios, prototype
├── .github/workflows/           # Scheduled GitHub Actions workflows (daily absence processing)
├── docs/
│   ├── DER.md                   # Complete 43-table Entity-Relationship Diagram (10 modules)
│   ├── ADRs/                    # Architecture Decision Records (ADR-001 through ADR-005)
│   └── specs/                   # SDD specifications for Scenarios 01–43 + REGISTRY.md
├── backend/
│   ├── app/src/
│   │   ├── clients/             # HTTP adapters for external APIs and Supabase Storage
│   │   ├── core/
│   │   │   ├── database.py      # SQLAlchemy engine configuration & table initialization
│   │   │   ├── models/          # 43 SQLAlchemy models across 10 domain modules
│   │   │   ├── repos/           # Data access layer
│   │   │   └── services/        # Domain business logic
│   │   └── web/
│   │       ├── api/             # 23 Flask blueprints (/api, /api/v1, /api/logistica, /api/sample-sets)
│   │       └── handlers/        # Centralized HTTP error handlers
│   ├── scripts/                 # Database seed scripts & PostgreSQL FK index optimizer
│   ├── tests/                   # Automated pytest suite (46 test files)
│   ├── Dockerfile               # Production container image (Python 3.13 + Gunicorn)
│   ├── main.py                  # Flask application entry point
│   ├── pyproject.toml           # Poetry dependencies & project metadata
│   └── .env.example             # Environment variable template
├── frontend/
│   ├── src/
│   │   ├── api/                 # Backend API client modules
│   │   ├── components/          # Reusable React UI components
│   │   └── pages/               # Role-specific application views
│   ├── package.json             # Frontend scripts and dependencies
│   └── vite.config.js           # Vite dev server & /api proxy configuration
├── render.yaml                  # Render Blueprint (Docker backend + Static Site frontend)
└── AGENTS.md                    # Engineering conventions and SDD rules
```

---

## External Integrations

All external services are encapsulated behind typed HTTP clients in `backend/app/src/clients/`:

- **Apigen (`apigen_client.py`):** Pathology gene lists, secondary-finding genes, and genetic variant classifications.
- **CDSS (`cdss_client.py`):** Clinical Decision Support System for presumptive diagnosis evaluation.
- **SNOMED CT (`snomed_client.py`):** Standardized clinical symptom search and coding.
- **Familiograma (`familiograma_client.py`):** Family pedigree PDF generation.
- **Audio Transcriptor (`transcriptor_client.py`):** OpenAI-compatible speech-to-text (defaults to Groq `whisper-large-v3-turbo`).
- **Obras Sociales (`obra_social_client.py`):** Health insurance catalog, coverage percentages, and authorization/appeal integration.
- **Cupones (`cupones_client.py`):** Coupon creation, QR/code validation, and redemption.
- **MercadoPago (`mercadopago_client.py`):** Checkout Pro payment preferences, payment verification, and HMAC webhook signature validation.
- **Route Optimization (`optimizacion_client.py`):** Optimal stop ordering for courier daily routes.
- **FedEx (`fedex_client.py`):** International shipment pickup scheduling for `SampleSet` dispatches.
- **Chatbot (`chatbot_client.py`):** Pathology Q&A assistant for patients.
- **Email (`email_client.py`):** Transactional emails (credentials, 2FA codes, extraction orders, reminders, results, VUS alerts).
- **Supabase Storage (`almacenamiento_client.py`):** Private object storage for PDFs, pedigrees, and raw sequencing files (automatically falls back to local disk when unconfigured).

---

## Getting Started

### Prerequisites

- **Python** >= 3.13
- **Poetry** >= 2.0
- **Node.js** >= 22 and **npm**
- **PostgreSQL** (recommended for full development; defaults to SQLite in-memory if `DATABASE_URL` is not changed)

### 1. Backend Setup

```bash
cd backend
cp .env.example .env
poetry install
```

Edit `backend/.env` to configure `DATABASE_URL`, `SECRET_KEY`, and any external API keys you need. Then initialize the database tables and start the Flask server:

```bash
poetry run flask --app main init-db
poetry run flask --app main run
```

The backend API runs at `http://127.0.0.1:5000` with a health check endpoint at `GET /api/health`.

### 2. Frontend Setup

In a separate terminal:

```bash
cd frontend
npm install
npm run dev
```

The Vite development server runs at `http://localhost:5173` and automatically proxies all `/api` requests to `http://127.0.0.1:5000`.

### 3. Seeding Demo Data (Optional)

To populate a persistent database with a unified demo dataset covering all user roles and end-to-end flows:

```bash
cd backend
poetry run python scripts/seed_demo_unificado.py
```

Pass `--con-mps1` to also pre-seed Mucopolysaccharidosis 1 (left unseeded by default for live creation demos).

If running against PostgreSQL, you can also create concurrent foreign-key indexes for query performance:

```bash
poetry run python scripts/optimizar_indices_pg.py
```

---

## Environment Variables

Copy [`backend/.env.example`](backend/.env.example) to `backend/.env`. Key variables include:

| Category | Variables |
| :--- | :--- |
| **Database** | `DATABASE_URL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE` |
| **Security & Runtime** | `SECRET_KEY`, `TZ` (`America/Argentina/Buenos_Aires`), `FRONTEND_URL` |
| **File Storage** | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_STORAGE_BUCKET` (default `exoma-storage`), or `STORAGE_DIR` for local disk |
| **Notifications** | `EMAIL_API_KEY`, `EMAIL_API_URL`, `BIOINFORMATICA_EQUIPO_EMAIL` |
| **Clinical & Logistics APIs** | `FAMILIOGRAMA_API_KEY`, `SNOMED_API_KEY`, `APIGEN_API_KEY`, `CDSS_API_KEY`, `CHATBOT_TOKEN`, `CUPONES_API_KEY`, `FEDEX_API_KEY`, `OBRA_SOCIAL_API_KEY` |
| **Audio Transcription** | `TRANSCRIPTOR_API_KEY`, `TRANSCRIPTOR_API_URL`, `TRANSCRIPTOR_MODEL` |
| **MercadoPago** | `MERCADOPAGO_ACCESS_TOKEN`, `MERCADOPAGO_WEBHOOK_SECRET`, `MERCADOPAGO_BASE_URL`, `MERCADOPAGO_NOTIFICATION_URL` |

---

## CLI Commands & Scheduled Jobs

All Flask CLI commands are executed from `backend/`:

| Command | Purpose |
| :--- | :--- |
| `poetry run flask --app main init-db` | Idempotently creates any missing tables in the configured database. |
| `poetry run flask --app main procesar-ausencias` | Processes expired extraction appointments without samples, applies the 5-absence rule, and sends notifications. Runs daily at `21:15 UTC` (`18:15 ART`) via [`.github/workflows/procesar-ausencias.yml`](.github/workflows/procesar-ausencias.yml). |
| `poetry run flask --app main procesar-recordatorios-vus` | Emits 30-day advance notices and 1-year re-evaluation reminders for studies with a **VUS** diagnosis. |
| `poetry run flask --app main procesar-cuotas-vencidas` | Marks overdue unpaid installments as `vencida` and notifies affected patients. |

---

## Testing & Code Quality

### Backend (from `backend/`)

```bash
# Run automated test suite
poetry run pytest

# Run Ruff linter
poetry run ruff check .
```

### Frontend (from `frontend/`)

```bash
# Run ESLint
npm run lint

# Create production bundle
npm run build
```

---

## Deployment

### Docker (Backend)

```bash
cd backend
docker build -t ttps-exoma-backend .
docker run -p 10000:10000 --env-file .env ttps-exoma-backend
```

On startup, the container runs `flask --app main init-db` (unless `SKIP_INIT_DB=1`) and serves the application with Gunicorn on port `10000` (configurable via `PORT`, `WEB_CONCURRENCY`, and `GUNICORN_TIMEOUT`).

### Render + Supabase

The repository includes a [`render.yaml`](render.yaml) Blueprint that provisions:

1. **`ttps-exoma-backend`**: Docker web service built from `backend/Dockerfile`, with health checks on `/api/health` and PostgreSQL/Storage integration via Supabase.
2. **`ttps-exoma-frontend`**: Static site built from `frontend/` (`npm ci && npm run build`) with `/api/*` rewrite routing to the backend service and SPA fallback to `/index.html`.

---

## Documentation & Specs

- **Entity-Relationship Diagram:** [`docs/DER.md`](docs/DER.md)
- **Specification Registry (Scenarios 01–43):** [`docs/specs/REGISTRY.md`](docs/specs/REGISTRY.md)
- **Architecture Decision Records:**
  - [ADR-001 — MercadoPago Installment Payments](docs/ADRs/ADR-001-pagos-en-cuotas-mercadopago.md)
  - [ADR-002 — Multi-Physician Authorization & Family Study Linking](docs/ADRs/ADR-002-autorizacion-multiple-medicos-y-vinculacion-familiar.md)
  - [ADR-003 — Immutable Modification Audit Log](docs/ADRs/ADR-003-registro-inmutable-de-modificaciones.md)
  - [ADR-004 — Low-Quality Korea Resampling & Annual VUS Follow-Up](docs/ADRs/ADR-004-remuestreo-calidad-corea-y-seguimiento-vus.md)
  - [ADR-005 — MercadoPago Integration Boundary (Scenarios 06 & 38)](docs/ADRs/ADR-005-frontera-mercadopago-escenarios-06-38.md)
- **Domain Glossary (LEL):** [`.ai/2-Glosario_LEL.md`](.ai/2-Glosario_LEL.md)
- **Business Scenarios:** [`.ai/3-Escenarios.md`](.ai/3-Escenarios.md)

---

## Authors

**Group 1 — TTPS-E**

- **Daniela Calizaya Villamonte** — [@danicavii](https://github.com/danicavii)
- **Juan Escudero** — [@JuanEsc17](https://github.com/JuanEsc17)
- **Malena Carrasco Dattoli** — [@maledattoli](https://github.com/maledattoli)
- **Marianela Alfonso** — [@Marian292](https://github.com/Marian292)
