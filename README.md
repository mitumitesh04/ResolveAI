# ResolveAI

ResolveAI is a project application for investigating invoice exceptions. It combines deterministic invoice checks with an evidence-oriented investigation flow and produces a policy-driven next action for an accounts-payable reviewer.

The core principle is simple: **code checks, the agent investigates, and policy decides**.

## Key features

- Upload PDF invoices and preserve the original file for retry and review.
- Extract invoice, vendor, PO, line-item, GST and bank fields with Gemini.
- Fall back to Groq, then an exact-file local cache when extraction providers are unavailable.
- Run deterministic checks for vendor, PO, line matching, arithmetic, GST, duplicates, cumulative billing and bank details.
- Handle missing or low-confidence invoice fields as review states instead of inventing values, and flag ambiguous bundled line mappings for manual review.
- Apply configurable line-price and cumulative-overrun tolerances when supplied through backend environment variables.
- Use explicit validation states: pass, fail, needs review, not evaluated and not applicable.
- Show evidence, investigation events, final decision and recommended action.
- Include the existing seeded run scenarios and four supplied sample invoice PDFs.
- Upload a purchase order independently, review extracted fields, save it to procurement records, or select an existing PO during invoice upload.
- Provide run history, replayable event streams, dashboard summaries and sample-only counterfactual previews.
- Initialize SQLite idempotently on startup without deleting uploaded records or documents.

## Architecture and workflow

```mermaid
flowchart LR
  U[PDF upload or sample] --> API[FastAPI API]
  API --> S[SQLite seed and file storage]
  API --> E[Gemini extraction]
  E --> G[Groq fallback]
  G --> C[Exact-file cache fallback]
  E --> V[Structured invoice]
  V --> R[Deterministic validation rules]
  R --> I[Evidence-backed investigation]
  I --> D[Central decision policy]
  D --> A[Recommended AP action]
  API --> UI[Next.js web app]
```

For an uploaded invoice, the API stores the PDF under `api/uploads/`, extracts the invoice, maps either the selected PO or the extracted PO reference to SQLite, runs the validation pipeline, emits events, and stores the completed run. A PO upload is extracted first, shown for review, and saved only after required fields are verified. The frontend consumes the run and its server-sent event stream.

## Repository structure

```text
InvoiceIQ/
├── api/
│   ├── app/                 # FastAPI application, extraction and pipeline
│   ├── tests/               # Offline regression and policy tests
│   ├── .env.example         # Backend configuration template
│   └── requirements.txt
├── data/
│   ├── invoices/            # Supplied sample PDFs
│   └── purchase_orders/     # Seeded procurement documents
├── web/
│   ├── app/                 # Next.js routes and pages
│   ├── components/          # Shared UI components
│   ├── lib/                 # API client, fixtures and run helpers
│   └── .env.example         # Frontend configuration template
├── ASSUMPTIONS.md
└── README.md
```

Runtime-only files such as the SQLite database, uploaded PDFs, provider cache, environment files, Python caches and Next.js build output are intentionally excluded from Git.

## Tech stack

- Backend: Python, FastAPI, Pydantic, SQLite, Uvicorn
- Extraction: Gemini primary, Groq fallback, local exact-file cache
- PDF handling: PyMuPDF for text-layer detection and Groq fallback input
- Frontend: Next.js 14, React 18, TypeScript, Lucide icons
- Tests: pytest, with no network calls required

## Screenshots

No screenshot files are currently stored in the repository. The running application includes the home page, live run view, invoice/PDF panel, evidence view, runs list and dashboard.

## Installation and setup

### Prerequisites

- Python 3.10 or newer
- Node.js 18 or newer and npm
- Optional Gemini and Groq API keys for live extraction

### Backend

```powershell
cd api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `api/.env` and add provider keys if live extraction is required. Never commit that file.

### Frontend

```powershell
cd web
npm install
Copy-Item .env.example .env.local
```

The default frontend configuration points to `http://127.0.0.1:8000`.

## Environment variables

The repository contains safe templates only:

- [`api/.env.example`](api/.env.example)
- [`web/.env.example`](web/.env.example)

Backend variables:

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini extraction key; leave blank to disable Gemini |
| `GEMINI_MODEL` | Gemini model name |
| `GROQ_API_KEY` | Optional Groq extraction fallback key |
| `GROQ_MODEL` | Groq model name |
| `AGENT_MODE` | Agent mode, normally `fallback` for this application |
| `EXTRACTION_PROMPT_VERSION` | Extraction prompt version marker |
| `FRONTEND_ORIGIN` | Allowed frontend origin for CORS |
| `LINE_PRICE_TOLERANCE_PCT` | Optional line-price tolerance; blank means price variance requires review |
| `CUMULATIVE_OVERRUN_TOLERANCE_PCT` | Optional cumulative quantity overrun tolerance; blank means overrun requires review |

Frontend variables:

| Variable | Purpose |
|---|---|
| `NEXT_PUBLIC_API_URL` | Base URL of the FastAPI service |

## Running the application

Open two PowerShell windows.

Backend:

```powershell
cd api
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend:

```powershell
cd web
npm run dev -- -H 127.0.0.1 -p 3001
```

Open <http://127.0.0.1:3001>. Restarting the backend preserves the SQLite database and uploaded documents. If a port is already in use, stop the existing process or choose another port and update the matching environment variable.

## API documentation

Interactive FastAPI documentation is available at <http://127.0.0.1:8000/docs> while the backend is running.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Health and provider configuration status |
| GET | `/api/samples` | List sample scenarios |
| GET | `/api/samples/{sample_id}/file` | Download/view a sample PDF |
| GET | `/api/purchase-orders?q={query}` | Search procurement records by PO number or vendor |
| GET | `/api/purchase-orders/{po_number}` | Get PO lines, ledger and remaining quantities |
| GET | `/api/purchase-orders/{po_number}/file` | View the stored PO document |
| POST | `/api/purchase-orders/extract` | Extract a new PO PDF for human review |
| POST | `/api/purchase-orders` | Save a reviewed PO and vendor record idempotently |
| POST | `/api/runs?sample_id={id}` | Start a seeded sample run |
| POST | `/api/runs` | Upload a PDF using multipart field `file` |
| GET | `/api/runs` | List runs, optionally filtered by `verdict` |
| GET | `/api/runs/{run_id}` | Get a complete run |
| GET | `/api/runs/{run_id}/events` | Get recorded run events |
| GET | `/api/runs/{run_id}/stream` | Stream run events with SSE |
| POST | `/api/runs/{run_id}/retry` | Retry extraction for a preserved upload |
| POST | `/api/runs/{run_id}/counterfactual` | Preview policy impact for sample runs |
| GET | `/api/runs/{run_id}/file` | View the run's invoice PDF |
| GET | `/api/stats` | Dashboard summary statistics |

## Testing and verification

Backend tests run offline:

```powershell
cd api
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH=(Get-Location).Path
pytest -q
python -m compileall -q app tests
```

Frontend typecheck and production build:

```powershell
cd web
npx tsc --noEmit
npm run build
```

The sample PDFs are checked-in supplied assets. The application does not generate or replace them.

The tests cover the four seeded outcomes, missing critical fields, ambiguous bundled lines, configured and missing tolerance values, PO/ledger consistency and the scanned-document limitation. Provider calls are not made by tests.

## Known limitations and future improvements

- This is a local assignment application, not a production accounting system.
- SQLite records and uploaded documents persist across API restarts. The currently running in-memory task/event stream is not a job queue; refresh after a process interruption may not resume an unfinished run.
- Provider extraction requires valid API credentials; the offline tests do not call providers.
- Gemini receives the original PDF and may interpret image-based documents, but OCR is not included or claimed. The Groq fallback requires a readable PDF text layer; scanned or poor-quality PDFs without one are reported as unavailable and can be retried after provider configuration.
- PDF preview depends on the browser's built-in PDF viewer.
- Uploaded PO ledger history is limited to records available in the seeded SQLite data and current application session.
- Future improvements could include durable authentication, a production database, richer PDF/OCR handling, configurable vendor/PO administration and broader integration tests.

## Security and Git hygiene

API keys, `.env` files, local databases, uploaded invoices, provider cache files, dependency folders, build output and Python caches are ignored by [`.gitignore`](.gitignore). Review `git status --ignored` before publishing and never force-add an ignored secret.
