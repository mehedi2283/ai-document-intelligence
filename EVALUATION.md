# Evaluation report

Measured by running the labeled dataset through the full running system (upload → queue → OCR/text extraction → LLM extraction → validation → database) and comparing every extracted field with the known correct answer.

Reproduce: `docker compose up -d`, then `python eval/evaluate.py`. Dataset: `eval/make_dataset.py` (seeded).

## Dataset

28 files containing 34 invoices, with 6 deliberately planted errors:

| File type | Files |
|---|---|
| Digital PDF | 10 |
| Multi-invoice PDF | 2 |
| Clean scan | 8 |
| Poor-quality scan | 6 |
| Excel | 1 |
| Corrupted file | 1 |

Suppliers, customers, line items, currencies (USD, EUR, GBP, CHF), tax rates and date formats (`2024-03-05`, `5 March 2024`, `March 5, 2024`) vary per invoice. Planted errors: 2 totals that don't match subtotal + tax, 2 line-item sums that don't match the subtotal, 2 missing invoice dates.

## Results

Providers: `openai` (run 2026-11-28T10:22:44+00:00), `regex` (run 2026-11-28T10:23:15+00:00). `regex` is the no-AI baseline used when no API key is set.

### Extraction accuracy

| Metric | openai | regex |
|---|---|---|
| All fields (per field) | 95.2% | 86.4% |
| Invoices with every field correct | 88.2% | 61.8% |
| Line items exactly right | 88.2% | 11.8% |
| Invoices found | 33/34 | 32/34 |
| Extra invoices (bad splits) | 1 | 2 |
| **Invented values** (field filled where the document has none) | 0 | 0 |
| &nbsp;&nbsp;invoice_number | 97.1% | 94.1% |
| &nbsp;&nbsp;invoice_date | 94.1% | 91.2% |
| &nbsp;&nbsp;supplier_name | 97.1% | 70.6% |
| &nbsp;&nbsp;customer_name | 91.2% | 85.3% |
| &nbsp;&nbsp;subtotal | 97.1% | 85.3% |
| &nbsp;&nbsp;tax | 94.1% | 88.2% |
| &nbsp;&nbsp;total | 94.1% | 82.4% |
| &nbsp;&nbsp;currency | 97.1% | 94.1% |

### Accuracy by file type (all fields)

| Metric | openai | regex |
|---|---|---|
| Digital PDF | 100.0% | 100.0% |
| Multi-invoice PDF | 100.0% | 100.0% |
| Clean scan | 100.0% | 85.9% |
| Poor-quality scan | 72.9% | 41.7% |
| Excel | 100.0% | 100.0% |

### Validation and review flags

| Metric | openai | regex |
|---|---|---|
| Planted errors caught | 6/6 | 4/6 |
| **Wrong values saved without a review flag** (silent errors) | 0/3 invoices with a wrong field | 0/11 invoices with a wrong field |
| Fully correct invoices flagged anyway (false alarms) | 2/24 | 12/16 |

### Reliability

| Metric | openai | regex |
|---|---|---|
| Document success rate | 100.0% (27/27) | 100.0% (27/27) |
| Document failure rate | 0.0% | 0.0% |
| Corrupted files rejected cleanly | 1/1 | 1/1 |

### Processing time

Measured per document by the pipeline (`processing_ms`), with 4 worker processes running in parallel.

| Metric | openai | regex |
|---|---|---|
| Average per document | 3.40 s | 2.23 s |
| Median (p50) | 3.39 s | 2.42 s |
| p95 | 6.20 s | 3.82 s |
| Whole dataset, wall clock (28 files) | 26 s | 18 s |
| &nbsp;&nbsp;Digital PDF, average | 3.37 s | 1.60 s |
| &nbsp;&nbsp;Multi-invoice PDF, average | 3.93 s | 1.19 s |
| &nbsp;&nbsp;Clean scan, average | 3.38 s | 3.08 s |
| &nbsp;&nbsp;Poor-quality scan, average | 3.49 s | 2.52 s |
| &nbsp;&nbsp;Excel, average | 2.32 s | 2.06 s |
| &nbsp;&nbsp;Step: extract_text, average | 1048 ms | 1379 ms |
| &nbsp;&nbsp;Step: ai_extract, average | 1065 ms | 2 ms |
| &nbsp;&nbsp;Step: validate, average | 36 ms | 22 ms |
| &nbsp;&nbsp;Step: embed, average | 947 ms | 803 ms |

## Errors, invoice by invoice

**openai**: 4 of 34 invoices had at least one wrong field.

| File | Invoice | Field | Expected | Extracted |
|---|---|---|---|---|
| poor_scan_01.pdf | INV-2024-5025 | invoice_date | 2024-07-12 | None |
| poor_scan_03.pdf | INV-2024-5027 | invoice number (no match) | INV-2024-5027 | v-2024-5027 |
| poor_scan_04.pdf | INV-2024-5028 | customer_name | Fourth Coffee | Fourth Cottee |
| poor_scan_06.pdf | INV-2024-5030 | customer_name | Fourth Coffee | Fourth Cottee |
| poor_scan_06.pdf | INV-2024-5030 | tax | 2437.08 | 2.44 |
| poor_scan_06.pdf | INV-2024-5030 | total | 14622.48 | 14.62 |

**regex**: 13 of 34 invoices had at least one wrong field.

| File | Invoice | Field | Expected | Extracted |
|---|---|---|---|---|
| scan_02.pdf | INV-2024-5018 | supplier_name | Alpine Ski House AG | Currency: CHF |
| scan_03.pdf | INV-2024-5019 | subtotal | 10791.0 | None |
| scan_03.pdf | INV-2024-5019 | tax | 1079.1 | 10.0 |
| scan_03.pdf | INV-2024-5019 | total | 11870.1 | None |
| scan_04.pdf | INV-2024-5020 | supplier_name | Proseware Security Ltd | Currency: GBP |
| scan_05.pdf | INV-2024-5021 | supplier_name | Tailspin Courier Co | Currency: USD |
| scan_06.pdf | INV-2024-5022 | supplier_name | Tailspin Courier Co | Currency: USD |
| scan_07.pdf | INV-2024-5023 | supplier_name | Adventure Works Catering | Currency: USD |
| scan_08.pdf | INV-2024-5024 | supplier_name | Alpine Ski House AG | Currency: CHF |
| poor_scan_01.pdf | INV-2024-5025 | invoice_date | 2024-07-12 | None |
| poor_scan_01.pdf | INV-2024-5025 | supplier_name | Adventure Works Catering | Currency: USD |
| poor_scan_01.pdf | INV-2024-5025 | customer_name | Trey Research | None |
| poor_scan_01.pdf | INV-2024-5025 | subtotal | 11089.0 | None |
| poor_scan_01.pdf | INV-2024-5025 | total | 11643.45 | None |
| poor_scan_02.pdf | INV-2024-5026 | supplier_name | Alpine Ski House AG | Currency: CHF |
| poor_scan_02.pdf | INV-2024-5026 | subtotal | 6940.0 | None |
| poor_scan_03.pdf | INV-2024-5027 | invoice number (no match) | INV-2024-5027 | None |
| poor_scan_04.pdf | INV-2024-5028 | customer_name | Fourth Coffee | Fourth Cottee |
| poor_scan_04.pdf | INV-2024-5028 | total | 3420.0 | None |
| poor_scan_05.pdf | INV-2024-5029 | invoice number (no match) | INV-2024-5029 | None |
| poor_scan_06.pdf | INV-2024-5030 | customer_name | Fourth Coffee | Fourth Cottee |
| poor_scan_06.pdf | INV-2024-5030 | tax | 2437.08 | None |
| poor_scan_06.pdf | INV-2024-5030 | total | 14622.48 | None |

## Limitations

- **Synthetic data.** The invoices are generated, so the correct answers are known exactly, but every invoice shares one layout family. Real supplier invoices vary far more; expect lower accuracy on them, especially for the regex baseline, which depends on fixed labels.
- **Small sample.** 34 invoices give a useful signal but wide error bars: one mistake moves invoice-level accuracy by about 3 percentage points.
- **LLM results vary slightly between runs.** Three OpenAI runs during development scored 95.2–96.3% of fields correct; the table shows the latest run. The regex baseline is deterministic.
- **Timing depends on the machine** (local Docker, 4 worker processes) and on the LLM provider's latency at run time. The first OCR and embedding calls include model warm-up.
- Matching is by invoice number; an invoice whose number was misread counts as not found, so all its fields count as wrong.
- **The poor-scan threshold was set from this data.** Clean scans here read at 94–96% OCR confidence and degraded ones at 79–90%, so invoices from pages below 92% are sent to review. Because the threshold was chosen by looking at this dataset, the silent-error figure is optimistic; it should be re-checked on real scans.

## What the evaluation changed

The first run found two problems, which were fixed before the results above were measured: (1) OCR misreads on poor scans ("Fourth Coffee" read as "Fourth Cottee") were saved without a review flag, so invoices from low-confidence scans now always go to review; (2) the invoice-number pattern could match across a line break ("INVOICE" in a letterhead plus "221" from the address below), which broke number detection and multi-invoice splitting on scans. Both fixes have regression tests.
