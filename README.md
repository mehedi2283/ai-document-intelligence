# AI-Powered Document Intelligence System

Upload invoices as PDF (digital or scanned), JPG/PNG/TIFF, XLSX/XLS or CSV. The system extracts the text (using OCR where needed), pulls out structured invoice fields with an LLM (Claude or OpenAI), validates them, and makes everything searchable through a REST API and a web UI.

## Run it

```bash
cp .env.example .env        # add ANTHROPIC_API_KEY or OPENAI_API_KEY (optional, see below)
docker compose up --build
```

- Web UI: http://localhost:3000
- API docs (Swagger): http://localhost:8000/docs

Pick the LLM with `LLM_PROVIDER=anthropic|openai|none` (left empty, the first provider with a key set is used; default models `claude-opus-5-5` and `gpt-4o`, override with `LLM_MODEL`). With no key, extraction falls back to a regex baseline, so the system runs fully offline but less accurately. The embedding model (`BAAI/bge-small-en-v1.5`, ~130 MB) downloads on first use.

### Tests

```bash
docker compose up -d db redis
docker compose run --rm api pytest -v
```

The unit tests (validation, extractors, LLM wrapper) also run outside Docker. The API tests skip themselves when PostgreSQL is not reachable, and the OCR tests skip when `tesseract` is not installed.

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
