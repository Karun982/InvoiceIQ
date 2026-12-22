# InvoiceIQ

**AI-powered invoice extraction, reconciliation, and financial intelligence.**

InvoiceIQ turns unstructured PDF and image invoices into structured accounting data using **Azure AI Document Intelligence**, reconciles line items and GST in **SQLite**, and lets you query your entire ledger in natural language with **Azure AI Foundry**.

![InvoiceIQ Overview](docs/screenshots/landing-overview.jpg)

---

## Key Features

### Smart Document Ingestion & Reconciliation
Upload single or mixed batches of **Sales** and **Purchase** invoices (`.pdf`, `.png`, `.jpg`, `.jpeg`). InvoiceIQ validates every file, extracts header and line-item fields via OCR, routes counterparty names accurately (customer for sales, vendor for purchases), and cross-checks quantities, unit prices, and subtotals—flagging any OCR discrepancies instead of silently storing wrong amounts.

![InvoiceIQ Document Intake](docs/screenshots/documents-intake.jpg)

### Multi-Invoice AI Financial Assistant
Ask questions across all uploaded invoices at once or scope to a specific document. The assistant calculates exact revenues, purchases, expenses, net balance, and GST breakdowns from SQLite, supports multi-turn follow-up questions, and formats responses with clean tables and line-item audits.

![InvoiceIQ Financial Assistant](docs/screenshots/ai-assistant.png)

### Accounting & Ledger Controls
- **Tax & GST Resolution:** Extracts `TotalTax`, itemized `TaxItems` (`CGST`, `SGST`, `IGST`), or infers tax (`total - subtotal`) with explicit tracking (`is_tax_inferred`).
- **Multi-Currency Aware:** Detects ISO currency codes and provides per-currency summaries alongside combined totals.
- **Deduplication & CRUD:** Re-uploads update existing records cleanly by transaction ID, with full `GET`, `PATCH`, and `DELETE` API support.
- **Light & Dark Themes:** Warm linen light theme and pure neutral dark mode persisted in the browser.

---

## Tech Stack

- **Backend:** Python 3.10+, FastAPI, Uvicorn, Pydantic v2
- **Database:** SQLite + SQLAlchemy 2.0 (foreign-key cascade enabled)
- **OCR:** Azure AI Document Intelligence (`prebuilt-invoice`)
- **AI / LLM:** OpenAI SDK + Azure AI Foundry (`gpt-5-mini`)
- **Frontend:** HTML5, CSS3, Vanilla JavaScript

---

## Quick Start

### 1. Clone & Install

```bash
git clone https://github.com/Karun982/InvoiceIQ.git
cd InvoiceIQ

python3 -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\Activate.ps1     # Windows PowerShell

pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
```

Add your Azure credentials to `.env`:

| Variable | Description | Default |
|---|---|---|
| `DOCUMENT_INTELLIGENCE_ENDPOINT` | Azure Document Intelligence endpoint | — |
| `DOCUMENT_INTELLIGENCE_API_KEY` | Azure Document Intelligence API key | — |
| `FOUNDRY_ENDPOINT` | Azure AI Foundry / OpenAI endpoint | — |
| `FOUNDRY_API_KEY` | Azure AI Foundry / OpenAI API key | — |
| `FOUNDRY_MODEL` | Model deployment name | `gpt-5-mini` |
| `INVOICEIQ_API_KEY` | Optional `X-API-Key` for `/api/*` routes | Unset |
| `ADMIN_API_KEY` | Optional `X-API-Key` for `POST /api/reset` | Unset |
| `CORS_ORIGINS` | Allowed frontend origins | `http://127.0.0.1:5500,http://localhost:5500` |
| `MAX_UPLOAD_BYTES` | Maximum upload size in bytes | `10485760` (10 MB) |

### 3. Run the Application

```bash
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Open the app at **`http://127.0.0.1:8000/ui/`** (interactive API docs are available at `http://127.0.0.1:8000/docs`).

> If you prefer serving static files separately, run `python3 -m http.server 5500` and open `http://127.0.0.1:5500/frontend/`.

---

## Project Structure

```text
InvoiceIQ/
├── backend/
│   └── main.py                 # FastAPI app, REST endpoints, upload validation & UI mount
├── src/
│   ├── invoice_processor.py    # Azure OCR extraction, normalization & line-item reconciliation
│   ├── classifier.py           # LLM document classifier (SALES, PURCHASE, EXPENSE, OTHER)
│   ├── database.py             # SQLAlchemy models, migrations & CRUD persistence
│   ├── analytics.py            # Revenue, purchase, expense, GST & currency aggregations
│   ├── agent.py                # Multi-invoice conversational AI & context builder
│   └── models.py               # Pydantic data schemas
├── frontend/                   # Web interface (CSS, JS, views)
├── docs/screenshots/           # UI previews
├── .env.example
└── requirements.txt
```

---

## API Reference

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/health` | Service health check |
| `POST` | `/api/documents/upload` | Upload, extract, classify & store an invoice |
| `GET` | `/api/documents` | List documents (`limit`, `offset` pagination) |
| `GET` | `/api/documents/{id}` | Get document details and line items |
| `PATCH` | `/api/documents/{id}` | Update document fields or classification |
| `DELETE` | `/api/documents/{id}` | Delete a document and its line items |
| `GET` | `/api/analytics/summary` | Get revenue, purchases, expenses, taxes & per-currency totals |
| `POST` | `/api/chat` | Query the AI assistant (`message`, optional `document_id` & `history`) |
| `POST` | `/api/reset` | Clear all documents and line items |

---

## Database Schema

- **`documents`**: `id`, `transaction_id` (unique), `document_type`, `party_name`, `transaction_date`, `due_date`, `subtotal`, `tax`, `is_tax_inferred`, `total_amount`, `currency`, `payment_status`, `created_at`, `updated_at`
- **`invoice_items`**: `id`, `document_id` (FK → `documents.id`, cascade delete), `description`, `quantity`, `unit_price`, `amount`, `raw_ocr_amount`, `is_inconsistent`, `inconsistency_note`

---

## Deploying to Vercel

InvoiceIQ is configured for single-project full-stack deployment on Vercel (`vercel.json` serves `frontend/` at `/` and routes `/api/*` to the FastAPI serverless function in `api/index.py`).

1. **Import the repository** into Vercel (Framework Preset: **Other**).
2. **Set Environment Variables** in Vercel Project Settings:
   - `DOCUMENT_INTELLIGENCE_ENDPOINT`
   - `DOCUMENT_INTELLIGENCE_API_KEY`
   - `FOUNDRY_ENDPOINT`
   - `FOUNDRY_API_KEY`
   - `FOUNDRY_MODEL` (e.g. `gpt-5-mini`)
   - `DATABASE_URL` *(recommended for persistence)*: a PostgreSQL connection string (e.g., Neon, Supabase, or Vercel Postgres). Without `DATABASE_URL`, Vercel falls back to ephemeral SQLite in `/tmp/invoiceiq.db`.
   - Optional: `INVOICEIQ_API_KEY`, `ADMIN_API_KEY`
3. **Deploy** via the Vercel dashboard or `npx vercel --prod`. Note that Vercel serverless request bodies are capped at 4.5 MB by the platform.

---

## License

Licensed under the MIT License. See `LICENSE` for details.
