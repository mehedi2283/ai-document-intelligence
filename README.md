# AI-Powered Document Intelligence System

Upload invoices as PDF (digital or scanned), JPG/PNG/TIFF, XLSX/XLS or CSV. The system extracts the text (using OCR where needed), pulls out structured invoice fields with an LLM (Claude or OpenAI), validates them, and makes everything searchable through a REST API and a web UI.

## Reviewer guide: run it in about 10 minutes

Everything runs in Docker, so you don't need to install Python, Node.js, PostgreSQL, Redis or Tesseract yourself.

### 1. Install (once)

| What | Why | Get it |
|---|---|---|
| **Docker Desktop** (Windows/macOS) or Docker Engine + Compose (Linux) | Runs all five services | https://docs.docker.com/get-docker/ |
| **Git** | To download the code | https://git-scm.com/downloads |
| An **OpenAI or Anthropic API key** (optional) | AI extraction. Without one, the system still runs using a no-AI pattern-matching extractor, which is less accurate. | https://platform.openai.com/api-keys or https://console.anthropic.com |
| Python 3.10+ (optional) | Only to re-run the evaluation script | https://www.python.org/downloads/ |

Give Docker at least **4 GB of memory** (Docker Desktop → Settings → Resources) and about **6 GB of free disk**. Ports **3000**, **8000** must be free.

### 2. Download and configure

```bash
git clone https://github.com/mehedi2283/ai-document-intelligence.git
cd ai-document-intelligence
cp .env.example .env          # Windows PowerShell: Copy-Item .env.example .env
```

Open `.env` and paste **one** key, for example `OPENAI_API_KEY=sk-...` (or `ANTHROPIC_API_KEY=...`). Leave it empty to run without AI. `.env` is git-ignored, so the key never gets committed.

### 3. Start

```bash
docker compose up --build
```

The **first build takes 5–10 minutes** (it downloads base images, Tesseract and Python/Node packages); later starts take seconds. It's ready when the log shows `Application startup complete` (API) and `celery@... ready` (worker). Then open:

- **Web app:** http://localhost:3000
- **API documentation** (interactive Swagger): http://localhost:8000/docs

### 4. Try it (5-minute tour)

The `samples/` folder has one file for each scenario in the brief. Drag all six onto the upload tray at http://localhost:3000:

| File | What to look for |
|---|---|
| `01_clean_invoice.pdf` | Every field extracted, status **Checked** |
| `02_batch_5_invoices.pdf` | One PDF split into **5 invoices** (one tab each); invoice 2004 spans two pages; 2002, 2003 and 2005 carry planted errors that are flagged |
| `03_scanned_invoice.pdf` | Image-only PDF read with **OCR**. Click a field: its value is boxed and magnified on the page image |
| `04_poor_quality_scan.pdf` | A blurry, tilted scan. OCR mistakes are flagged for review instead of saved silently |
| `05_ledger_for_crossverify.xlsx` | Excel read without the AI. On invoice INV-2024-3001, click **Compare** to see the PDF-vs-Excel mismatch (total 862.62 vs 999.99) |
| `06_corrupted.pdf` | Fails cleanly with a readable error |

Then: correct a wrong total on the review page and watch the arithmetic check turn green, and try **Search** with *Similar meaning*, e.g. "printer toner and paper". The first semantic search takes a few seconds while the embedding model loads.

### 5. Run the tests

```bash
docker compose run --rm api pytest -v       # 56 tests; needs the stack from step 3 running
```

Saved output from our run: [reports/test-results.txt](reports/test-results.txt).

### 6. Re-run the evaluation (optional)

With the stack running: `python eval/evaluate.py`. It uploads the 28-file labeled dataset, scores every field, deletes its uploads again and rewrites [EVALUATION.md](EVALUATION.md). It uses only Python's standard library. With an API key set it makes about 33 LLM calls (cents).

### 7. Stop and reset

```bash
docker compose down        # stop; data is kept
docker compose down -v     # stop and delete all data (database, uploads, downloaded model)
```

### Troubleshooting

| Problem | Fix |
|---|---|
| `Cannot connect to the Docker daemon` / `pipe ... not found` | Start Docker Desktop and wait until it says it's running |
| `port is already allocated` | Another program uses port 3000 or 8000. Stop it, or change the left-hand port in `docker-compose.yml` (e.g. `"3001:3000"`) |
| Invoices show "Read by pattern matching (no AI key set)" | No key was found. Put it in `.env` (not `.env.example`), then `docker compose up -d api worker` |
| Upload works but nothing processes | Check the worker: `docker compose logs worker` |
| Build fails while downloading packages | Network hiccup; run `docker compose build` again |

### Configuration reference

All settings live in `.env` (see `.env.example`). `LLM_PROVIDER=anthropic|openai|none` picks the LLM; left empty, the first provider with a key set is used. Default models are `claude-opus-5-5` and `gpt-4o`; override with `LLM_MODEL`. `API_KEY` makes the API require an `X-API-Key` header. The embedding model (`BAAI/bge-small-en-v1.5`, ~130 MB) downloads on first use.

## Results at a glance

Measured on a labeled set of 34 invoices in 28 files (details and method in [EVALUATION.md](EVALUATION.md)):

| | OpenAI (gpt-4o) | No-AI baseline |
|---|---|---|
| Fields extracted correctly | 95.2% | 86.4% |
| Invoices with every field correct | 88.2% | 61.8% |
| Values invented where the document has none | 0 | 0 |
| Planted errors caught by validation | 6/6 | 4/6 |
| Wrong values saved without a review flag | 0 | 0 |
| Document success rate | 100% | 100% |
| Average processing time per document | 3.4 s | 2.2 s |

```bash
python eval/evaluate.py      # re-run against the running stack (stdlib only)
```

Full test output: [reports/test-results.txt](reports/test-results.txt). AI use and prompts: [AI_DISCLOSURE.md](AI_DISCLOSURE.md).

## Architecture

```mermaid
flowchart LR
  UI[Next.js UI] -->|REST| API[FastAPI]
  API -->|metadata, results, search| PG[(PostgreSQL + pgvector)]
  API -->|enqueue job| R[(Redis)]
  R --> W[Celery workers]
  W --> PG
  W --> S1[1 detect type: magic bytes]
  S1 --> S2[2 text: PyMuPDF / Tesseract+OpenCV / pandas]
  S2 --> S3[3 split pages into invoices]
  S3 --> S4[4 LLM structured extraction: Claude or OpenAI]
  S4 --> S5[5 validation rules]
  S5 --> S6[6 embeddings]
```

| Concern | Choice | Why |
|---|---|---|
| API | FastAPI | The OCR and data libraries are in Python, so the backend is one language; Swagger docs come free |
| Background jobs | Celery + Redis | Retries, late acks (a crashed worker's job is re-queued), horizontal scaling by adding workers |
| Storage + search | PostgreSQL + pgvector | One database for metadata, JSON, full-text (`tsvector`) and vector search |
| PDF | PyMuPDF | Fast; tells us per page whether real text exists or the page is a scan |
| OCR | Tesseract + OpenCV preprocessing | Upscale, denoise, Otsu threshold for poor-quality scans; per-word confidence |
| Spreadsheets | pandas + openpyxl/xlrd | All sheets; header row auto-detected; known columns mapped without an LLM call |
| LLM | Claude (`messages.parse`) or OpenAI (`chat.completions.parse`), same Pydantic schema and prompt; chosen by `LLM_PROVIDER` | The schema forces valid JSON; nullable fields plus prompt rules stop invented values |
| Embeddings | fastembed (local ONNX) | No extra API key, 384 dimensions |

### Pipeline details

- **File type** is detected from magic bytes, never from the extension alone.
- **PDF pages** with fewer than 30 characters of embedded text are rendered at 300 DPI and sent to OCR. A damaged page becomes an empty page instead of failing the whole file.
- **Splitting**: in a multi-invoice PDF, a page with a new invoice number starts a new invoice. Groups are capped at 10 pages, so a failed split never sends 1000 pages to the LLM in one request.
- **Spreadsheets** that have an invoice-number column are mapped directly to invoices, one per number with line items grouped under it. Sheets without one go to the LLM as text.
- **No invented values**: every field is nullable, the prompt forbids guessing or calculating, and the model lists the fields it is unsure about in `uncertain_fields`. Those fields get confidence 0.5 and are flagged for review.
- **Failures**: unreadable files fail permanently with a reason. LLM outages and rate limits retry with backoff. Any failed document can be reprocessed.

### Validation rules

| Rule | Severity |
|---|---|
| `missing_field`: invoice_number, invoice_date, supplier_name or total is missing | error |
| `invalid_number`, `invalid_date` | error |
| `total_mismatch`: subtotal + tax ≠ total (±0.01) | error |
| `line_items_mismatch`: Σ line items ≠ subtotal | error |
| `duplicate_invoice`: same number and supplier from the same kind of source | error |
| `line_item_math`: qty × unit price ≠ amount | warning |
| `low_confidence`: the model was unsure about a field | warning (flags review) |
| `future_date`, `negative_amount`, `invalid_currency` | warning |

Any error or `low_confidence` issue sets `needs_review`. A PDF and a spreadsheet that contain the same invoice are not duplicates; you compare them with `GET /invoices/{id}/crossverify`.

## Database schema

```mermaid
erDiagram
  documents ||--o{ pages : has
  documents ||--o{ invoices : contains
  documents ||--o{ processing_events : logs
  invoices ||--o{ line_items : has
  invoices ||--o{ validation_issues : has
  invoices ||--o{ corrections : audit
  documents { int id PK  string filename  string file_type  string sha256  string status  int progress  text error  int processing_ms }
  pages { int id PK  int document_id FK  int page_no  text text  bool ocr_used  float ocr_confidence }
  invoices { int id PK  int document_id FK  string invoice_number  date invoice_date  string supplier_name  string customer_name  numeric subtotal  numeric tax  numeric total  string currency  jsonb field_confidence  jsonb raw_json  bool needs_review  tsvector search_tsv  vector embedding }
  line_items { int id PK  int invoice_id FK  text description  numeric quantity  numeric unit_price  numeric amount }
  validation_issues { int id PK  int invoice_id FK  string rule  string severity  string field  text message }
  corrections { int id PK  int invoice_id FK  string field  text old_value  text new_value }
  processing_events { int id PK  int document_id FK  string stage  string status  int duration_ms  text message }
```

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/documents` | Upload one or more files (multipart `files`) |
| GET | `/documents?status=&q=` | List documents and their processing status |
| GET | `/documents/{id}` | Status, progress and processing history |
| GET | `/documents/{id}/invoices` | Extracted invoices with line items, issues and corrections |
| GET | `/documents/{id}/pages` | Extracted page text with OCR confidence; spreadsheet pages also as a table |
| GET | `/documents/{id}/pages/{n}/image` | The original page as a PNG, for side-by-side review |
| GET | `/documents/{id}/pages/{n}/find?q=` | Where a value is printed on the page (text positions for digital PDFs, OCR word boxes for scans) |
| DELETE | `/documents/{id}` | Permanently delete a document, its extracted data and the stored file |
| POST | `/documents/{id}/reprocess` | Re-run a failed (or any finished) document |
| GET | `/invoices/{id}` | One invoice |
| PATCH | `/invoices/{id}` | Manual correction: logged, then re-validated |
| GET | `/invoices/{id}/crossverify` | Compare with other records of the same invoice number |
| GET | `/search?q=&mode=keyword\|semantic&supplier=&date_from=&date_to=&min_total=&max_total=&needs_review=` | Search |

Set `API_KEY` to require an `X-API-Key` header on every request.

## Security notes

- Uploads: content-type sniffing, size limit (`MAX_UPLOAD_MB`), random storage names (user filenames are never used as paths), containers run as non-root.
- Document text is passed to the LLM as data inside `<document>` tags, and the prompt says to ignore instructions found in it.
- All queries are parameterised through SQLAlchemy.
- Known gap: the demo bakes the API key into the browser bundle. Production needs a login and a server-side proxy.
