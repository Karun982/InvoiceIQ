# InvoiceIQ — AI-Powered Invoice Processing & Financial Intelligence

InvoiceIQ is an end-to-end invoice extraction, reconciliation, persistence, and conversational AI platform. It combines **Azure AI Document Intelligence** (`prebuilt-invoice`) for OCR parsing, a **FastAPI** backend with **SQLite / SQLAlchemy 2.0** for relational storage, deterministic financial analytics, and an **LLM-powered assistant** (Azure AI Foundry / OpenAI, defaulting to `gpt-5-mini`) to answer grounded natural-language questions across all uploaded invoices simultaneously.

---

## Table of Contents

- [Project Overview & Pages](#project-overview--pages)
- [Screenshots](#screenshots)
- [System Architecture & Data Flow](#system-architecture--data-flow)
- [Core Capabilities](#core-capabilities)
- [Module-by-Module Breakdown](#module-by-module-breakdown)
- [Tech Stack](#tech-stack)
- [Project Directory Structure](#project-directory-structure)
- [Prerequisites](#prerequisites)
- [Local Setup & Installation](#local-setup--installation)
- [Environment Variables Reference](#environment-variables-reference)
- [Running the Application](#running-the-application)
- [API Documentation & Endpoints](#api-documentation--endpoints)
- [Database Schema](#database-schema)
- [Automated Testing](#automated-testing)
- [Troubleshooting](#troubleshooting)
- [License](#license)

---

## Project Overview & Pages

InvoiceIQ consists of three lightweight, responsive web pages backed by a single FastAPI application, with persistent **Light Mode** (warm linen `#faf7f2`, forest green `#113125`, terracotta `#e05a36`) and **Dark Mode** (pure neutral obsidian/zinc `#09090b` / `#121215`) stored in `localStorage`:

1. **Overview Landing Page (`frontend/index.html` → `/ui/index.html`)**
   - Introduces the 5-step invoice pipeline (**Capture → Extract → Classify → Reconcile → Analyze**), core accuracy controls (counterparty routing, duplicate update handling, transparent tax tracking, currency-aware totals), and an extracted invoice preview card (`PUR-2026-0872.pdf`).
   - Top navigation provides direct access to **Documents**, **AI Assistant**, and the **Light/Dark** theme toggle.

2. **Documents Intake Workspace (`frontend/upload.html` → `/ui/upload.html`)**
   - **Invoice Type Classification:** Two-card selector (**↗ Sales Invoice** vs. **↓ Purchase Invoice**) sets the default classification for newly added files without overwriting files already in the queue; each queued file also has an individual type dropdown (`Sales` / `Purchase`).
   - **Drag-and-Drop & Multi-File Queue:** Accepts `.pdf`, `.jpg`, `.jpeg`, and `.png` invoices (validated client-side and server-side up to `10 MB` per file, with magic-byte verification).
   - **Processing Pipeline Panel & Results:** Shows the 4-stage intake pipeline (`Capture & Extract`, `Classify & Context`, `Store Securely`, `Analyze with AI`) and renders per-file extraction results with counterparty name, ledger badge, currency-formatted total, and error banners if validation or OCR fails.

3. **Financial Intelligence Assistant (`frontend/chat.html` → `/ui/chat.html`)**
   - **Live Multi-Invoice Context Header:** Displays active document counts and loaded party names across Sales, Purchase, and Expense records (`● Live Context (All Invoices)`), along with **Clear chat** and **+ Upload** controls.
   - **Quick Suggestion Prompts & Multi-Turn Chat:** One-click financial queries (*Sales vs Purchases*, *Summarize Invoices & Net Balance*, *Tax Breakdown*, *Purchase Line Items*, *Vendors & Clients*), multi-turn conversation history (`history`), typing indicator, and a Markdown renderer supporting headings, lists, inline/fenced code blocks, and tables.

---

## Screenshots

### 1. Landing Overview (`index.html`)
![InvoiceIQ Landing Overview](docs/screenshots/landing-overview.jpg)

### 2. Documents Intake Workspace (`upload.html`)
![InvoiceIQ Documents Intake Workspace](docs/screenshots/documents-intake.jpg)

### 3. Financial Intelligence Assistant (`chat.html`)
![InvoiceIQ Financial Intelligence Assistant](docs/screenshots/ai-assistant.png)

---

## System Architecture & Data Flow

```text
                               ┌────────────────────────┐
                               │     User / Browser     │
                               │  (Light / Dark Theme)  │
                               └───────────┬────────────┘
                                           │
            ┌──────────────────────────────┼──────────────────────────────┐
            │                              │                              │
            ▼                              ▼                              ▼
 [ Landing Overview ]           [ Documents Intake ]           [ AI Assistant Chat ]
  frontend/index.html            frontend/upload.html           frontend/chat.html
            │                              │                              │
            │                              │ POST /api/documents/upload   │ POST /api/chat
            └──────────────────────────────┴──────────────┬───────────────┘
                                                          ▼
                       ┌──────────────────────────────────────────────────────────────────┐
                       │                 FastAPI Application (backend/main.py)            │
                       │       • Serves /ui/* static files + /api/* REST endpoints        │
                       │       • Validates file extension, size & magic bytes             │
                       │       • Runs blocking OCR/LLM/DB work off the event loop         │
                       └───────────┬──────────────────────┬───────────────────────┬───────┘
                                   │                      │                       │
                                   ▼                      ▼                       ▼
                    [ Azure Document Intelligence ]  [ LLM Classifier ]   [ Business AI Agent ]
                       src/invoice_processor.py       src/classifier.py      src/agent.py
                                   │                      │                       │
                                   └──────────┬───────────┘                       │
                                              ▼                                   │
                                  [ Normalization & Math ]                        │
                                   • Party routing (Sales vs Purchase)            │
                                   • GST extraction & inference                   │
                                   • Line-item reconciliation                     │
                                              │                                   │
                                              ▼                                   │
                                   [ SQLite Database ] ◄──────────────────────────┘
                                     src/database.py     + src/analytics.py
                                     (invoiceiq.db)
```

### End-to-End Request Lifecycle
1. **Validation & Intake:** `POST /api/documents/upload` checks the filename, extension (`.pdf`, `.png`, `.jpg`, `.jpeg`), chunked byte limit (`MAX_UPLOAD_BYTES`, default 10 MB), non-empty body, and file magic bytes (`%PDF-`, PNG header, JPEG SOI bytes) before writing a temporary file.
2. **OCR Extraction & Normalization:** `src/invoice_processor.py` sends the file to Azure Document Intelligence (`prebuilt-invoice`) in a threadpool. Counterparty extraction (`extract_party_name`) uses `document_type` to prioritize **Customer** fields for `SALES` invoices and **Vendor/Supplier** fields for `PURCHASE`/`EXPENSE` invoices, collapsing multiline OCR text into clean single-line strings.
3. **Classification Fallback:** If `document_type` is omitted (or outside `SALES`/`PURCHASE`/`EXPENSE`/`OTHER`), `src/classifier.py` classifies the structured document JSON into `SALES`, `PURCHASE`, `EXPENSE`, or `OTHER` via the configured Foundry/OpenAI model.
4. **Reconciliation & Tax Verification:**
   - Line items are verified against `quantity × unit_price` and the invoice `subtotal` (`reconcile_line_items`), preserving raw OCR amounts in `raw_ocr_amount` and flagging anomalies with `is_inconsistent = True` and an explanatory `inconsistency_note`.
   - Taxes resolve in priority order (`TotalTax` → `TaxItems` array → `CGST`/`SGST`/`IGST`/`GST` components → line-item taxes → explicit `0.0` → inferred `total_amount - subtotal` marked with `is_tax_inferred = True`).
5. **SQLite Persistence:** `src/database.py` stores the document and line items with UTC `created_at`/`updated_at` timestamps, generates an `AUTO-<uuid>` ID if OCR extracted no invoice number, updates existing records and replaces line items cleanly on duplicate `transaction_id`, and enforces `PRAGMA foreign_keys=ON`.
6. **Multi-Invoice AI Reasoning:** `POST /api/chat` aggregates exact metrics via `src/analytics.py` (including per-currency breakdowns and `EXPENSE`/`net_tax` totals), wraps the untrusted OCR JSON payload in `<invoice_data_json>` inside the user prompt (separate from system instructions), includes up to 10 recent conversation turns (`history`), and bounds detailed line-item payloads (`MAX_DETAILED_DOCUMENTS = 25`) to prevent unbounded token growth.

---

## Core Capabilities

* **Counterparty-Aware Extraction:** Prevents `SALES` invoices from recording your own company name as the party by checking `CustomerName`/`BillingAddressRecipient` first for `SALES` and `VendorName`/`SupplierName` first for `PURCHASE`.
* **Robust Number & Date Parsing:** Preserves negative signs on currency values (e.g., `-₹500.00`, `(250.25)`), strips Indian `/-` suffixes, rejects `NaN`/`Inf`/`bool`, strips ISO timestamps without truncating weekday names, and parses ISO, European, US (`MM/DD/YYYY`), and month-name date formats into `14 November 2026` format.
* **Any-Currency Support:** Extracts any 3-letter ISO currency code (`[A-Z]{3}`), formats reconciliation notes in the document's own currency, and provides per-currency summaries (`by_currency`, `has_mixed_currencies`) when mixed currencies exist.
* **Non-Destructive Duplicate Updates:** Re-uploading an invoice with an existing `transaction_id` updates its metadata and replaces its line items (including when the new extraction has `0` items) rather than creating duplicate rows.
* **Full Backend CRUD & Security Controls:** Supports paginated listing, single-invoice inspection, partial updates (`PATCH`), cascade deletion (`DELETE`), optional constant-time `X-API-Key` auth (`INVOICEIQ_API_KEY` / `ADMIN_API_KEY`), configurable `CORS_ORIGINS`, and sanitized HTTP `500` responses.

---

## Module-by-Module Breakdown

| File | Responsibility |
|---|---|
| [`backend/main.py`](backend/main.py) | FastAPI app with `lifespan` DB startup, `/ui` static file serving, CORS, optional `X-API-Key` guards, upload validation (size + magic bytes + threadpool), CRUD routes, analytics endpoint, chat endpoint, and reset endpoint. |
| [`src/invoice_processor.py`](src/invoice_processor.py) | Lazy Azure Document Intelligence client, field extraction helpers, `normalize_number` / `normalize_date`, `extract_party_name`, `extract_currency_code`, `extract_tax`, and `reconcile_line_items`. |
| [`src/classifier.py`](src/classifier.py) | Lazy Foundry/OpenAI classifier (`SALES`, `PURCHASE`, `EXPENSE`, `OTHER`) with fenced-JSON parsing and prompt-data isolation. |
| [`src/database.py`](src/database.py) | SQLAlchemy 2.0 ORM (`DocumentDB`, `InvoiceItemDB`), SQLite `PRAGMA foreign_keys=ON`, safe `ALTER TABLE` column migrations in `init_db()`, `save_document`, paginated queries, `update_document`, `delete_document`, and `reset_database`. |
| [`src/analytics.py`](src/analytics.py) | Deterministic financial aggregators (`calculate_revenue`, `calculate_purchases`, `calculate_expenses`, `calculate_net_balance`, `calculate_estimated_profit`, `calculate_sales_tax`, `calculate_purchase_tax`, `calculate_total_tax`, `calculate_net_tax`, `calculate_currency_breakdown`). |
| [`src/agent.py`](src/agent.py) | Context builder (`build_agent_context`), bounded document serializer (`format_document`, `get_all_invoices`), history formatter, and `ask_business_agent()` using the OpenAI Responses API against Azure AI Foundry. |
| [`src/models.py`](src/models.py) | Pydantic v2 models (`InvoiceItem`, `BusinessDocument`). |
| [`frontend/index.html`](frontend/index.html) | Marketing & pipeline overview page with extracted invoice preview card. |
| [`frontend/upload.html`](frontend/upload.html) & [`frontend/js/upload.js`](frontend/js/upload.js) | Sales/Purchase intake workspace with drag-and-drop queue, per-file type selector, client-side validation, sequential upload status, and currency-formatted result cards. |
| [`frontend/chat.html`](frontend/chat.html) & [`frontend/js/chat.js`](frontend/js/chat.js) | Conversational assistant UI with live ledger context badge, quick-prompt chips, multi-turn `history`, request locking, and custom Markdown table/code/list renderer. |
| [`frontend/js/theme.js`](frontend/js/theme.js) & [`frontend/css/style.css`](frontend/css/style.css) | Persistent Light/Dark theme switcher (`localStorage`) and responsive editorial stylesheet. |

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend Framework** | Python 3.10+ (tested on 3.14), FastAPI, Uvicorn, Pydantic v2 |
| **Database & ORM** | SQLite (`PRAGMA foreign_keys=ON`), SQLAlchemy 2.0 |
| **OCR & Extraction** | Azure AI Document Intelligence SDK (`prebuilt-invoice`) |
| **LLM & Classification** | OpenAI Python SDK connected to Azure AI Foundry (`gpt-5-mini` default) |
| **Frontend** | Semantic HTML5, CSS3 (Variables, Grid, Flexbox, `100dvh`), Vanilla ES6+ JavaScript |
| **Automated Testing** | Pytest 9.2+, FastAPI `TestClient`, isolated `tmp_path` SQLite fixtures, `unittest.mock` |

---

## Project Directory Structure

```text
InvoiceIQ/
├── backend/
│   ├── __init__.py
│   └── main.py                 # FastAPI routes, lifespan, validation, /ui static mount
├── frontend/
│   ├── css/
│   │   └── style.css           # Light/Dark editorial design system & responsive layout
│   ├── js/
│   │   ├── chat.js             # Chat client, Markdown renderer, history, context loader
│   │   ├── theme.js            # Light/Dark mode toggle persisted in localStorage
│   │   └── upload.js           # Multi-file validation, queue state & upload handler
│   ├── chat.html               # Financial Intelligence Assistant UI
│   ├── index.html              # Product overview landing page
│   └── upload.html             # Documents Intake workspace
├── src/
│   ├── __init__.py
│   ├── agent.py                # Multi-invoice AI reasoning & prompt-isolated context
│   ├── analytics.py            # Revenue, purchase, expense, tax & currency metrics
│   ├── classifier.py           # Automated document type classifier
│   ├── database.py             # SQLAlchemy models, migrations & CRUD persistence
│   ├── invoice_processor.py    # Azure OCR extraction, tax & line-item reconciliation
│   └── models.py               # Pydantic schemas
├── tests/
│   ├── conftest.py             # Isolated tmp_path SQLite & seeded sample fixtures
│   ├── test_api_endpoints.py   # FastAPI integration tests
│   └── test_invoice_iq.py      # Extraction, math, DB, classifier & agent unit tests
├── data/
│   └── invoices/               # Sample invoice PDFs (gitignored except .gitkeep)
├── docs/
│   └── screenshots/            # Application UI screenshots embedded in README
├── .env.example                # Environment variable template
├── .gitignore
├── invoiceiq.db                # Local SQLite database (created automatically on startup)
├── requirements.txt            # Python dependencies (including pytest)
└── README.md
```

---

## Prerequisites

1. **Python 3.10+** (`python3 --version`).
2. **Azure AI Document Intelligence** resource (Endpoint URL + API Key).
3. **Azure AI Foundry / OpenAI** resource with a deployed chat model (default `gpt-5-mini`, Endpoint URL + API Key).

---

## Local Setup & Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/Karun982/InvoiceIQ.git
   cd InvoiceIQ
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate        # macOS / Linux
   # .venv\Scripts\Activate.ps1     # Windows PowerShell
   ```

3. **Install dependencies:**
   ```bash
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

4. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Fill in your credentials in `.env`.

---

## Environment Variables Reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `DOCUMENT_INTELLIGENCE_ENDPOINT` | Yes (for OCR) | — | Azure Document Intelligence endpoint URL |
| `DOCUMENT_INTELLIGENCE_API_KEY` | Yes (for OCR) | — | Azure Document Intelligence API key |
| `FOUNDRY_ENDPOINT` | Yes (for AI) | — | Azure AI Foundry / OpenAI resource endpoint |
| `FOUNDRY_API_KEY` | Yes (for AI) | — | Azure AI Foundry / OpenAI API key |
| `FOUNDRY_MODEL` | No | `gpt-5-mini` | Model deployment used by `agent.py` and `classifier.py` |
| `MAX_UPLOAD_BYTES` | No | `10485760` (10 MB) | Maximum upload file size in bytes |
| `CORS_ORIGINS` | No | `http://127.0.0.1:5500,http://localhost:5500` | Comma-separated allowed CORS origins |
| `INVOICEIQ_API_KEY` | No | Unset | Optional `X-API-Key` required on `/api/*` endpoints when set |
| `ADMIN_API_KEY` | No | Falls back to `INVOICEIQ_API_KEY` | Optional `X-API-Key` protecting `POST /api/reset` |

---

## Running the Application

### Start Backend Server (Includes Built-in UI)

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

*Note: `invoiceiq.db` and its schema migrations initialize automatically on startup via FastAPI `lifespan`.*

### Serve the Frontend

**Option A — Built into FastAPI (Single Server, Recommended):**
Open directly while `uvicorn` is running:
- Landing Page: `http://127.0.0.1:8000/ui/index.html`
- Documents Intake: `http://127.0.0.1:8000/ui/upload.html`
- AI Assistant Chat: `http://127.0.0.1:8000/ui/chat.html`
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`

*(When accessed via `/ui/*`, `upload.js` and `chat.js` automatically route API calls to `window.location.origin`, so running on any custom port such as `8010` works without changing frontend code.)*

**Option B — Separate Static Server (`http.server` or VS Code Live Server):**
```bash
python3 -m http.server 5500
```
Then open `http://127.0.0.1:5500/frontend/index.html`.

---

## API Documentation & Endpoints

| Method | Endpoint | Description | Request Body / Params |
|---|---|---|---|
| `GET` | `/` | Root status check | None |
| `GET` | `/api/health` | Service healthcheck | None |
| `POST` | `/api/documents/upload` | Validate, OCR-extract, reconcile & store invoice | Multipart `file`, optional `document_type` (`SALES`, `PURCHASE`, `EXPENSE`, `OTHER`; omitted triggers AI classifier) |
| `GET` | `/api/documents` | List processed documents (paginated) | Query: `limit` (`1–500`, default `100`), `offset` (`>= 0`) |
| `GET` | `/api/documents/{id}` | Retrieve single invoice with line items | Path: `id` (`int`) |
| `PATCH` | `/api/documents/{id}` | Partially update invoice fields/classification | JSON (`DocumentUpdateRequest`) |
| `DELETE` | `/api/documents/{id}` | Delete invoice and cascade-delete its line items | Path: `id` (`int`) |
| `GET` | `/api/analytics/summary` | Aggregate revenue, purchases, expenses, taxes & per-currency breakdown | None |
| `POST` | `/api/chat` | Conversational query across all invoices (or one `document_id`) | JSON: `{"message": str, "document_id": Optional[int], "history": Optional[list]}` |
| `POST` | `/api/reset` | Purge all documents and line items | Optional `X-API-Key` header if `ADMIN_API_KEY` is configured |

### Example: Analytics Summary (`GET /api/analytics/summary`)

```json
{
  "success": true,
  "revenue": 153400.0,
  "purchases": 336300.0,
  "expenses": 0.0,
  "net_balance": -182900.0,
  "estimated_profit": -182900.0,
  "sales_subtotal": 130000.0,
  "purchase_subtotal": 285000.0,
  "sales_tax": 23400.0,
  "purchase_tax": 51300.0,
  "total_tax": 74700.0,
  "net_tax": -27900.0,
  "document_count": 2,
  "currencies": ["INR"],
  "has_mixed_currencies": false,
  "by_currency": {
    "INR": {
      "document_count": 2,
      "revenue": 153400.0,
      "purchases": 336300.0,
      "expenses": 0.0,
      "net_balance": -182900.0,
      "estimated_profit": -182900.0,
      "sales_subtotal": 130000.0,
      "purchase_subtotal": 285000.0,
      "sales_tax": 23400.0,
      "purchase_tax": 51300.0,
      "total_tax": 74700.0,
      "net_tax": -27900.0
    }
  }
}
```

### Example: Multi-Turn Chat (`POST /api/chat`)

```bash
curl -X POST "http://127.0.0.1:8000/api/chat" \
  -H "Content-Type: application/json" \
  -d '{
    "message": "What is my net balance and tax breakdown?",
    "history": [
      {"role": "user", "content": "How many invoices are loaded?"},
      {"role": "assistant", "content": "There are 2 invoices loaded."}
    ]
  }'
```

---

## Database Schema

Managed via SQLAlchemy 2.0 in `src/database.py` with `PRAGMA foreign_keys=ON` enabled on SQLite connections:

```text
┌──────────────────────────────────────┐       ┌──────────────────────────────────────┐
│             documents                │       │            invoice_items             │
├──────────────────────────────────────┤       ├──────────────────────────────────────┤
│ id (PK, Integer, Indexed)            │◄──┐   │ id (PK, Integer, Indexed)            │
│ transaction_id (String, Unique, Idx) │   └───│ document_id (FK -> documents.id)     │
│ document_type (String, Indexed)      │       │ description (String)                 │
│ party_name (String)                  │       │ quantity (Float)                     │
│ transaction_date (String)            │       │ unit_price (Float)                   │
│ due_date (String)                    │       │ amount (Float)                       │
│ subtotal (Float)                     │       │ raw_ocr_amount (Float)               │
│ tax (Float)                          │       │ is_inconsistent (Boolean)            │
│ is_tax_inferred (Boolean)            │       │ inconsistency_note (String)          │
│ total_amount (Float)                 │       └──────────────────────────────────────┘
│ currency (String)                    │
│ payment_status (String)              │
│ created_at (String, UTC ISO-8601)    │
│ updated_at (String, UTC ISO-8601)    │
└──────────────────────────────────────┘
```

---

## Automated Testing

InvoiceIQ includes **42 automated tests** using mocked Azure/OpenAI clients and an `autouse` `tmp_path` SQLite fixture (`tests/conftest.py`), so running tests never modifies your local `invoiceiq.db` and requires no live cloud calls.

Run the full test suite:

```bash
PYTHONPATH=. .venv/bin/pytest tests/ -v
```

### Coverage Summary
- **Extraction & Normalization:** `SALES` vs `PURCHASE` counterparty routing, multiline whitespace normalization, negative currency amounts, `NaN`/`Inf`/`bool` rejection, ISO/EU/US date parsing, arbitrary ISO currency codes, `TotalTax` vs `TaxItems` (`CGST`+`SGST`) deduplication, explicit zero tax, inferred tax, and line-item mathematical reconciliation (`PUR-2026-0872` anomaly test).
- **Database & Analytics:** Auto-generated fallback `transaction_id`, duplicate replacement (including empty `[]` line items), SQLite cascade deletion of `invoice_items`, multi-currency breakdowns, `EXPENSE` metrics, and `net_tax`.
- **Classifier & AI Agent:** Markdown-fenced JSON parsing, empty-DB & single-invoice scoping, `MAX_DETAILED_DOCUMENTS` context bounding, conversation `history` forwarding, and `<invoice_data_json>` prompt isolation.
- **FastAPI Endpoints:** `/api/health`, `/ui/index.html` static mount, upload validation (empty file, spoofed magic bytes, unsupported extensions, `MAX_UPLOAD_BYTES` `413`, OCR `ValueError` `422`), auto-classification, pagination, `PATCH`/`DELETE` lifecycle, `POST /api/reset`, `ADMIN_API_KEY` protection, and `/api/chat`.

---

## Troubleshooting

* **`RuntimeError: DOCUMENT_INTELLIGENCE_ENDPOINT is not set.` or `FOUNDRY_ENDPOINT is not set`:** Ensure `.env` exists in the project root with valid Azure credentials.
* **Port `8000` already in use (`Errno 48`):** Stop the existing process on port `8000` or launch on another port (e.g. `--port 8010`) and open `http://127.0.0.1:8010/ui/index.html`.
* **CORS blocked on custom frontend origin:** Add the origin to `CORS_ORIGINS` in `.env` (or serve the UI directly from `/ui/index.html` on the FastAPI server).
* **401 Unauthorized on `/api/documents` or `/api/reset`:** Check whether `INVOICEIQ_API_KEY` or `ADMIN_API_KEY` is set in `.env` and supply the matching `X-API-Key` header.

---

## License

This project is licensed under the MIT License. See `LICENSE` for details.
