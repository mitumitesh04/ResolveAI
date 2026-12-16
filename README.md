# ResolveAI

ResolveAI is a project application for investigating invoice exceptions. It combines deterministic invoice checks with an evidence-oriented investigation flow and produces a policy-driven next action for an accounts-payable reviewer.

The core principle is simple: **code checks, the agent investigates, and policy decides**.

## Key features

- Upload PDF invoices and preserve the original file for retry and review.
- Extract invoice, vendor, PO, line-item, GST and bank fields with Gemini.
- Fall back to Groq, then an exact-file local cache when extraction providers are unavailable.
- Run deterministic checks for vendor, PO, line matching, arithmetic, GST, duplicates, cumulative billing and bank details.
- Handle missing or low-confidence invoice fields as review states instead of inventing values, and flag ambiguous bundled line mappings for manual review.
- Route failed and review-required checks to relevant evidence sources using a deterministic exception-to-query mapping; reuse vendor, PO, ledger, arithmetic and invoice-history data retrieved during processing.
- Use one LLM evidence-synthesis phase to explain retrieved facts, unresolved questions and their impact. The LLM does not select queries, change validation results or make policy decisions.
- Record actual tool inputs, outputs, outcomes and evidence references in the chronological run trace; provider and tool failures remain explicit.
- Show a compact investigation summary with retrieved evidence, references and raw tool details available on expansion.
- Recommend concrete follow-up actions for duplicate invoices, missing vendor approval and incomplete bank verification.
- Review vendor approval and bank-account/IFSC details inside the existing Procurement PO review flow; vendor data is saved against the normalized supplier GSTIN without creating duplicate records.
- Keep missing vendor approval and bank details in review, rejected vendors and malformed bank details as failures, and expose only masked account values in API responses and run history.
- Distinguish a new duplicate submission from retrying its existing run; duplicate matching uses completed invoice history and normalized invoice numbers and vendor GSTINs.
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
  R --> Q[Deterministic exception-to-query mapping]
  Q --> T[Reused procurement vendor history and arithmetic evidence]
  T --> I[Single LLM evidence-synthesis phase]
  I --> F[Evidence-linked findings and uncertainty]
  F --> D[Deterministic decision policy]
  D --> A[Recommended AP action]
  API --> UI[Next.js web app]
```

For an uploaded invoice, the API stores the PDF under `api/uploads/`, extracts the invoice, maps either the selected PO or the extracted PO reference to SQLite, and runs deterministic checks. Failed and review-required checks map deterministically to relevant evidence sources. Investigation reuses records already retrieved during invoice processing where possible, including the PO ledger; there is no separate LLM query-planning phase. One synthesis phase explains the retrieved evidence, uncertainty and impact. Actual tool inputs, outputs, outcomes, evidence references and findings are recorded in the run event history and evidence JSON. If no provider is configured or a request fails, investigation is explicitly marked unavailable and the deterministic policy still decides. The LLM does not edit check results, financial values or the final decision. The run page presents a concise, unlabelled investigation summary; retrieved evidence, references and raw tool inputs/outputs remain expandable. Recommended actions use the relevant exception, such as verifying a previous invoice, requesting vendor approval or completing bank verification. A PO upload is extracted first, shown for review, and saved only after required fields are verified. The frontend consumes the run and its server-sent event stream.

Duplicate detection compares normalized invoice numbers and vendor GSTINs in completed run history. The same number and vendor is a confirmed duplicate; similar commercial details may be a potential match, while the same number for a different vendor is not treated as a duplicate. Retrying an existing uploaded run marks that run in progress and clears its prior extraction before processing, so it does not match itself as a new duplicate.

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

Edit `api/.env` and add provider keys for live extraction and exception investigation. Never commit that file.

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
| `AGENT_MODE` | Run metadata label; configured Gemini/Groq keys determine investigation provider use |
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
| GET | `/api/vendors?q={query}` | List or search vendors with masked account details |
| POST | `/api/vendors` | Create a vendor record |
| PUT | `/api/vendors/{vendor_id}` | Update approval and verified bank details |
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

The tests cover seeded outcomes, missing critical fields, ambiguous bundled lines, configured and missing tolerance values, PO/ledger consistency, vendor onboarding and persistence, approval/bank-detail statuses, exception-directed investigation tools, evidence sufficiency, provider failures, policy outcomes, duplicate submissions versus retries, and actionable recommendation titles. Provider calls are mocked in investigation tests; no network calls are made by tests.

## Known limitations and future improvements

- This is a local assignment application, not a production accounting system.
- SQLite records and uploaded documents persist across API restarts. The currently running in-memory task/event stream is not a job queue; refresh after a process interruption may not resume an unfinished run.
- Full vendor bank-account numbers are stored in the local SQLite database so validation can compare them with invoice data; API responses, run history, and the Procurement list expose only a masked suffix. SQLite is not encrypted at rest, so this demo should not be used for real banking data.
- Provider extraction requires valid API credentials; the offline tests do not call providers.
- Gemini receives the original PDF and may interpret image-based documents, but OCR is not included or claimed. The Groq fallback requires a readable PDF text layer; scanned or poor-quality PDFs without one are reported as unavailable and can be retried after provider configuration.
- PDF preview depends on the browser's built-in PDF viewer.
- Uploaded PO ledger history is limited to records available in the seeded SQLite data and current application session.
- Future improvements could include durable authentication, a production database, richer PDF/OCR handling, and broader integration tests.

## Security and Git hygiene

API keys, `.env` files, local databases, uploaded invoices, provider cache files, dependency folders, build output and Python caches are ignored by [`.gitignore`](.gitignore). Review `git status --ignored` before publishing and never force-add an ignored secret.
