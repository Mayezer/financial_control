# Financial Control

A local, single-user application built with Java 25, Spring Boot, Angular, and PostgreSQL. The initial environment, category creation/listing/renaming (F1-03), income/expense recording with duplicate submission protection (F1-04/F1-05), transaction listing with combined filters (F1-06), transaction editing/deletion (F1-07), and monthly/category reports (F1-08/F1-09) are implemented. Phase 1 has passed its complete acceptance flow (F1-10), including validation, rollback, and persistence after service restarts and container recreation, as described in the [FSD](docs/FSD.md). Phase 2 receipt scope, field rules, and reference samples (F2-01) were approved on December 4, 2026. Receipt limits and retention are confirmed, and an isolated Java/Docker proof verifies the selected PDF, OCR, and XLSX tools (F2-02); receipt batch uploads with atomic original storage, format/size checks, and seven-day original retention are implemented (F2-03). An internal PDF text reader now locates issue-date, final-total, and issuer candidates while preserving the original document identity (F2-04). A local Portuguese OCR reader handles scanned PDFs, JPG/JPEG, and PNG through the same field selector, with document-specific failures and bounded processing (F2-05). Internal field validation now checks exact BRL amounts, the local issue date, issuer identity, and whole-batch export eligibility while classifying content, technical, and interruption failures (F2-06). Persisted batch attempts, automatic reading, and progress tracking are implemented (F2-07). Complete XLSX generation, atomic publication, authorized local download, and independent seven-day spreadsheet retention are implemented (F2-08). Technical-failure and interruption reprocessing with duplicate-request protection is implemented (F2-09). Crash recovery now has dedicated checks for abandoned attempts, unpublished candidates, and preserved committed spreadsheets (F2-10). Planning documents and test reports under `docs/` remain local and are excluded from Git.

## Setup and execution

Requirements: Docker Engine 28 or later and Docker Compose with `--wait` support. Published ports bind only to `127.0.0.1`. PostgreSQL stays on an internal network shared only with the backend. The frontend and API also share a bridge network for local port forwarding. The first build downloads public dependencies and images.

Create the local configuration with a random password. This command preserves an existing `.env`:

```bash
python3 - <<'PY'
import os
import secrets
from pathlib import Path

path = Path('.env')
if not path.exists():
    content = Path('.env.example').read_text().replace(
        'POSTGRES_PASSWORD=\n', f'POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n')
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
        file.write(content)
PY
docker compose up --build -d --wait
```

Open the [local interface](http://127.0.0.1:4200). The [API readiness endpoint](http://127.0.0.1:8080/api/actuator/health/readiness) returns `UP` when PostgreSQL is available. If the database is unavailable, the API returns HTTP 503 and the interface lets you check again. This single-user mode has no login.

The `.env` file configures credentials, the application time zone, and host ports. The API uses `/api`, which the frontend forwards to the backend without CORS or external services. Outside Compose, the backend defaults to `127.0.0.1`; inside its container, it listens on the service network while the host port remains restricted to loopback. The configured time zone determines today's date for rejecting future transactions, independently of browser or container time zones.

All three services run without root. Their images update distribution packages during the build. PostgreSQL uses the 18.6 base image with the same data format and volume; it starts directly as the `postgres` operating-system user without `gosu`. The application's SQL account still shares administrative privileges. Separating those roles remains a recommendation in the local [F1-02 security report](docs/tests/F1-02-security/report.md).

Stop the application with `docker compose down`. The `postgres-data` volume preserves data across stops and container recreation. **`docker compose down --volumes` deletes data**; use it only to discard a test database. Changing the password in `.env` does not change the password of an initialized database.

## Categories

Open **Categorias** in the navigation or the [local categories section](http://127.0.0.1:4200/#categories). The list starts empty. Create the first category by name and use **Renomear** to change it. Renaming preserves the identifier. The interface and API reject empty or whitespace-only names. Category deletion is not available yet.

The API exposes `GET /api/categories`, `POST /api/categories` with `{"name":"Groceries"}`, and `PUT /api/categories/{id}` with the new name. Listing returns `id` and `name` objects, also used by the transaction form's category selector.

## Recording income and expenses

Open **Lançamentos** in the navigation or the [local transaction form](http://127.0.0.1:4200/#transactions). Select **Entrada** (income) or **Saída** (expense), then enter a positive amount in Brazilian reais, an existing category, and the movement date. Description is optional. If there are no categories, the form directs you to create one in **Categorias** and prevents submission. **Atualizar categorias e data** refreshes those references without clearing the form.

Enter amounts without thousands separators: `1000,00`, `80,00`, or `0,10`. A decimal point is also accepted, as in `80.00`. Zero, negative values, letters, and more than two decimal places are rejected without rounding. The date must be a valid calendar day on or before today in the application time zone, initially `America/Sao_Paulo`. The interface refreshes that reference from the backend before submission and displays field errors. Failed submissions preserve the entered values.

`GET /api/transactions/context` returns `today` (`YYYY-MM-DD`) and `timeZone`. `POST /api/transactions` requires an `Idempotency-Key` header containing a UUID and accepts:

```json
{
  "type": "EXPENSE",
  "amount": "80.00",
  "categoryId": 1,
  "movementDate": "2026-11-10",
  "description": "Weekly groceries"
}
```

Use an actual category identifier. Supported types are `INCOME` and `EXPENSE`. The API requires `amount` as a **decimal string with a point**, preserved as Java `BigDecimal` and PostgreSQL `numeric`. JSON numbers and comma decimals are rejected by this contract to avoid precision loss. HTTP 201 includes the identifier and persisted fields, with the amount remaining a string. Invalid fields return HTTP 400 with `message` and `fields`. Database unavailability returns HTTP 503 without confirming a save. Migration V3 adds transactions; V4 adds a unique request identity; V5 preserves original creation receipts independently of subsequent edits and deletions, including existing records.

The submit button is disabled while a request is in progress. Each new transaction request receives a UUID. Reusing the same identity with equivalent valid data returns HTTP 201 with the same transaction, including concurrent submissions and retries after service restarts. Reusing an identity with different valid data returns HTTP 409 without modifying the original. Comparison follows the same normalization as creation: exact decimal amount and description with leading/trailing whitespace removed. A new identity allows a separate expense with identical data. Missing or malformed identities return HTTP 400.

If a response is lost or takes longer than 15 seconds, the form preserves the attempt and offers **Confirmar lançamento pendente** (confirm pending transaction). This resends the original data and identity without duplicating the record. Fields stay locked until confirmation or definitive rejection. The attempt is saved in the browser tab's session storage before submission; reloading the page or navigating between sections in that tab preserves recovery. The browser must allow session storage. Closing the tab or clearing its session ends automatic recovery, so confirm pending attempts before closing. After success, a new form receives a new identity. API request identities remain in PostgreSQL independently of the browser tab. Original creation receipts survive editing and deletion: replaying an old request returns its original HTTP 201 result without reverting an edit or recreating a deleted transaction. The ledger shows the current state. The receipt retains the original fields for duplicate protection; deleting a transaction removes it from the active ledger.

## Browsing and filtering transactions

The **Extrato financeiro** (financial ledger) appears below the form in **Lançamentos**. It initially lists all transactions, ordered by movement date from newest to oldest, with newer identifiers first on the same day. Each row shows the calendar date, description, current category name, type, and exact amount in BRL. Missing descriptions display **Sem descrição**. Renaming a category also updates its name in historical entries.

Combine any of **Mês** (month), **Ano** (year), **Tipo** (type), and **Categoria** (category), then choose **Aplicar filtros**. Blank fields include all values; a month without a year includes that month across all years. Years must be whole numbers from 1 to 9999. **Limpar filtros** restores the complete list. A query with no matches displays guidance to change the filters or record a transaction. Query failures have a separate error state and a retry button. **Atualizar extrato**, retries, and successful creations reload the last applied filters; draft filter edits take effect when applied. The ledger uses the same local access restrictions as the form.

`GET /api/transactions` returns a JSON array with the persisted fields from creation plus `categoryName`. Optional query parameters are `month` (1–12), `year` (1–9999), `type` (`INCOME` or `EXPENSE`), and `categoryId` (a positive 64-bit integer). All supplied filters are combined with AND. Omit unused parameters; supplied empty or malformed values return HTTP 400 with field errors. Valid filters with no matches, including an unknown category identifier, return HTTP 200 with `[]`. Database unavailability returns HTTP 503. For example:

```text
GET /api/transactions?month=11&year=2026&type=EXPENSE&categoryId=1
```

Amounts remain decimal strings and dates remain `YYYY-MM-DD`, without timezone conversion. Listing reuses the existing schema and migrations. Editing and deletion are available through the row actions described below. Monthly and category reports are available together in the section described below.

## Editing and deleting transactions

In **Extrato financeiro**, choose **Editar** on the required row. The editor opens with the current type, exact amount, category, movement date, and description. Correct the fields and select **Salvar alterações**. Amounts accept a comma or point without thousands separators, as in the creation form. The editor and backend reapply the creation rules, including an existing category, a positive exact amount with at most two decimal places, and a valid date up to today in the application time zone. The calendar is refreshed before saving. **Cancelar edição** discards the draft without changing the record.

Choose **Excluir** and then **Confirmar exclusão** to remove a transaction permanently from the active ledger. **Cancelar exclusão** leaves it unchanged. Save/delete controls prevent repeated clicks while a request is pending. The ledger refreshes only after confirmation and keeps the last applied filters; moving a transaction to another month or category can remove it from that filtered view. Unsaved filter changes stay in the controls until applied.

Failures preserve the edit fields and do not display a success message or optimistically replace/remove a ledger row. A database failure before commit rolls the operation back entirely. If a response is lost, the server may already have committed: cancel and refresh the ledger to check the current state before another attempt. Edit drafts are kept while the editor is open; navigation or reload discards them. This differs from the creation form's session recovery.

`PUT /api/transactions/{id}` accepts the same body as creation, without an `Idempotency-Key`, and returns HTTP 200 with the updated transaction and the same identifier. `DELETE /api/transactions/{id}` returns HTTP 204 without a body. Invalid fields or malformed identifiers return HTTP 400; an absent or previously deleted transaction returns HTTP 404. Database failures return HTTP 503. Each update/delete is one atomic SQL statement; creation reserves its identity and stores its result in one database transaction. An old creation request cannot restore an edited or deleted record; a new request identity can create a separate transaction.

## Monthly and category reports

Open **Relatório mensal** in the navigation or the [local monthly report](http://127.0.0.1:4200/#reports). The initial month and year come from the backend calendar in the configured application time zone. Select both fields and choose **Consultar período** to see total income, total expenses, and the monthly balance. The balance is income minus expenses for that period, including negative results. The report uses each transaction's movement date and does not carry forward balances from earlier months.

**Totais por categoria** appears below the monthly summary for the same applied month and year. Each row shows the current category name and separate income and expense totals; **Total do mês** matches the summary above. Categories with the same name remain separate by identifier. Only categories with movements in the selected period appear, ordered by name with stable identity ordering for ties. Renaming a category updates historical report names without changing amounts or links. Confirmed edits and deletions affect the groups on the next query.

A month with no transactions shows three zero totals and **Nenhum lançamento neste período**, with no category rows. A month with equal income and expenses has a zero balance without being marked empty. **Atualizar relatório** refreshes the last applied period while preserving draft filter edits. Opening the section again also fetches current data, so confirmed creations, edits, and deletions appear on the next query. A failed query hides previous totals and provides a retry; it never presents unavailable data as an empty month.

`GET /api/reports/monthly?month=11&year=2025` requires `month` (1–12) and `year` (1–9999) and returns:

```json
{
  "month": 11,
  "year": 2025,
  "income": "1000.00",
  "expenses": "80.00",
  "balance": "920.00",
  "transactionCount": 2,
  "categories": [
    {"categoryId": 1, "categoryName": "Groceries", "income": "0.00", "expenses": "80.00", "transactionCount": 1},
    {"categoryId": 2, "categoryName": "Salary", "income": "1000.00", "expenses": "0.00", "transactionCount": 1}
  ]
}
```

Missing, empty, or malformed periods return HTTP 400 with field errors. Valid empty periods return HTTP 200 with `"0.00"` totals and a zero count; database unavailability returns HTTP 503. A single SQL aggregate groups the current ledger by category identifier and current name, using PostgreSQL `numeric`. Java `BigDecimal` sums those same groups into the monthly totals, so both views use the same database snapshot. Empty periods return `"categories": []`. All monetary results remain strings with two decimal places, including sums above JavaScript's safe integer range. The frontend formats those strings without floating point conversion. Existing migrations suffice; original creation receipts do not contribute to reports after an entry is edited or deleted.

## Receipt scope and reference samples (F2-01)

The approved initial scope is simple Portuguese-language receipts in BRL, with one receipt per file and an identifiable issuer, issue date, and total paid. It covers text PDFs, scanned PDFs without embedded text, JPG/JPEG, and PNG. The product owner approved this scope, the field rules, and the reference sample checks on December 4, 2026, completing F2-01.

The approved rules select the explicitly identified issue date rather than a due date; the date must exist and be on or before today in `America/Sao_Paulo`. The labeled total paid takes precedence over subtotal, discount, cash tendered, and change. Amounts use Brazilian notation, remain positive exact decimals with at most two decimal places, and are never implicitly rounded. The issuer is the identified issuing business, preserving spelling and accents while normalizing whitespace. Missing, invalid, or conflicting candidates identify the affected field; an unreadable document requires a legible replacement. A batch with any content error cannot publish a partial spreadsheet.

The local [F2-01 review report](docs/tests/F2-01/report.md) and [sample manifest](docs/tests/F2-01/manifest.json) describe **15 synthetic documents**, including six accepted cases and nine rejection cases. Each file has an expected result or a field-specific rejection and a SHA-256 fingerprint. Cases cover all four formats, subtotal versus total, issue versus due date, missing fields, unreadable content, ambiguous fields, invalid dates/amounts, and future dates. The future-date case uses a fixed reference day of December 4, 2026, independently of when the corpus is inspected. Three valid files define the future CA-04 three-row export; two valid files plus a missing-total file define CA-05 failure without partial download.

Review the originals and expected results through the local gallery:

```bash
python3 -m http.server 42121 --bind 127.0.0.1 --directory docs/tests/F2-01
```

Then open the [F2-01 sample review](http://127.0.0.1:42121/). This serves only fictitious review material, independently of the application and database. The corpus, previews, generator, and reports stay under the Git-ignored `docs/` directory. Structural verification checks formats, PDF text/image layers, exact expected values, and file integrity; it does not run application extraction or OCR. F2-02 defines the tools and operational rules below. Upload, extraction, validation, processing, and XLSX publication/download are implemented in F2-03–F2-08; reprocessing follows in F2-09.

## Receipt batch uploads and original storage (F2-03)

Open **Comprovantes** to upload one receipt per PDF, JPG/JPEG, or PNG. Select 1–10 files, at most 10 MiB per file and 50 MiB for the sum of file bytes. PDFs must have 1–10 pages; images must not exceed 20 million decoded pixels. The backend checks extension, signature, PDF structure, and image decoding independently of the declared MIME. Empty, encrypted, corrupt, incompatible, oversized, and excessive uploads are rejected as a whole. Field meaning and receipt readability are checked in subsequent extraction stages.

`POST /api/receipt-batches` accepts multipart parts named `files`, with `X-Receipt-Upload: 1`. The custom header prevents cross-site HTML form uploads; cross-origin access is not enabled. HTTP 201 confirms that all originals and their SHA-256 hashes were committed. Validation returns HTTP 400 with `message` and an optional one-based `filePosition`; the proxy may return HTTP 413 for requests over its transport limit. A missing upload header is rejected with HTTP 403. Storage failure returns HTTP 503. After an uncertain response, refresh the list and check for confirmation before sending again.

Migration V6 stores original bytes (`bytea`) and batch metadata in the existing PostgreSQL volume. One database transaction creates the batch, stores each original, and records confirmation. Failure or interruption before commit leaves no confirmed or partially stored batch. The originals have no HTTP download endpoint or public filesystem path. The database remains internal, and interface/API ports remain bound to loopback. Keep the existing database volume to preserve uploads when recreating containers; a complete database backup contains receipt originals and must remain private.

`GET /api/receipt-batches` returns the 50 most recently confirmed batches and the application time zone, with file names, sizes, hashes, page counts, and retention timestamps; it never returns document bytes or extracted text. The interface initially shows **Aguardando**, confirmation, and the originals' expiry. F2-07 automatically processes confirmed batches with the F2-04/F2-05 readers and F2-06 validator, showing persisted progress and problems; F2-08 publishes complete XLSX downloads, while reprocessing follows in F2-09. Uploads do not create financial entries or change reports.

Original retention starts at `uploadConfirmedAt`; `originalsExpireAt` is exactly 168 hours later. Availability uses the backend clock and ends at the exact expiry instant, without depending on physical cleanup. Startup and hourly cleanup clear expired bytes without active processing reservations while retaining metadata and original timestamps. The interface then says **Originais expirados. Envie os arquivos novamente.** F2-07 protects originals reserved by an active attempt and releases abandoned reservations before startup cleanup.

Verify with synthetic fixtures and real PostgreSQL in a separate disposable Compose project:

```bash
python3 scripts/verify_receipt_uploads.py
# Keep the isolated review instance open after successful verification:
python3 scripts/verify_receipt_uploads.py --keep
```

The verifier requires the local synthetic F2-01 corpus and F2-02 page-count fixtures. Reports and sanitized evidence are written under the Git-ignored `docs/tests/F2-03/`. It checks all formats, inclusive limits, rejection/rollback, an incomplete HTTP upload, a process kill before confirmation, exact original hashes after restart/recreation, expiry, and unchanged financial data. The default run removes only its own test containers and volume; `--keep` prints the local review URL and cleanup command. Latest local verification on December 5, 2026 passed **117/117 integration checks**, **81/81 Java tests**, **123/123 Angular tests**, and **20/20 environment regression checks**; the production frontend build passed. Browser review also confirmed a three-file upload and persistence after reload. The owner approved the F2-03 tests on December 5, 2026 and authorized the next commit/push to `main`.

## Reading receipt PDF text (F2-04)

The backend includes an internal reader for the embedded text of already validated PDFs, using the existing PDFBox 3.0.8 dependency. It locates issue-date, final-total, and issuer candidates from explicit Portuguese labels, preserving the original UUID, filename, and SHA-256 hash. It reads across pages in visual order, without relying on a fixture filename, issuer name, or fixed coordinates. Subtotals, discounts, cash received, change, due dates, and customer names do not replace the requested fields.

Field candidates retain their text, including missing, empty, repeated, or conflicting values. Calendar/BRL validation and conflict resolution are implemented by the shared F2-06 validator described below. A PDF with no embedded text indicates that OCR is required; it is not presented as a validated receipt. The field selector is separate from PDF loading and is also used by the F2-05 OCR reader. Parser failures use a sanitized message, and the reader does not log receipt text.

This internal reader is now used by the F2-07 batch coordinator, which persists validated results and progress. F2-08 now publishes the complete XLSX after whole-batch validation. The reader itself does not change financial entries.

Verify the actual backend classes against the approved synthetic text PDFs S01/S05 and the scanned PDF S02:

```bash
python3 scripts/verify_receipt_pdf_text.py
```

The verifier requires Docker and the local F2-01 corpus. It builds the backend, then runs the PDF reader and original Java regression suites offline in a disposable test container with read-only fixture mounts. Use the F2-05 verifier below for the complete suite including OCR references. It compares S01/S05 with their approved hashes and expected fields, including the R$ 80.00 final total in S05, and checks that S02 requires OCR. Additional tests cover page/order changes, whitespace, labels, provenance, auxiliary fields, conflicting/missing candidates, and sanitized failures. It leaves the running application and database untouched. Reports and a local review page are written under Git-ignored `docs/tests/F2-04/`. On December 5, 2026, the backend build and **96/96 Java tests** passed, including all 15 reader cases and the 81 existing regression cases.

To review the results after successful verification:

```bash
python3 -m http.server 42124 --bind 127.0.0.1 --directory docs/tests/F2-04
```

Open the [F2-04 test review](http://127.0.0.1:42124/). The owner approved the F2-04 tests on December 5, 2026. The 13th commit, `33e5721` (`feat: read receipt PDF text and locate labeled fields (F2-04)`), has been pushed to `main`.

## Local OCR for receipt images and scanned PDFs (F2-05)

`ReceiptOcrReader` reads an already validated original with local Tesseract 5.5.2 and the Portuguese model (`por --oem 1 --psm 6`). It decodes JPG/JPEG and PNG through ImageIO and renders scanned PDFs through the existing PDFBox dependency. All pages belong to one receipt. Rendering starts at 150 DPI and reduces resolution before allocation when necessary to stay within 20 million pixels. Images are checked before decoding; PDF pages are processed one at a time, up to the existing ten-page limit.

The reader passes recognized text to the same `ReceiptFieldCandidates` selector as F2-04. It preserves the original UUID, filename, and SHA-256 in successful results and failures. Missing, conflicting, and invalid field candidates pass unchanged to the shared F2-06 validator. No recognized text produces `UNREADABLE`; corrupt/incompatible documents, an unavailable OCR executable, process failure, timeout, interruption, and local read/cleanup failures have separate sanitized reasons. Raw OCR text and subprocess diagnostics are not logged.

Each OCR process has a 30-second deadline and one OpenMP thread. Timeout or interruption kills the process; interruption preserves the Java thread flag. Commands use `ProcessBuilder` without a shell. The original filename is never used as a temporary path or command argument. Private temporary images and text are deleted after success or failure. The build and runtime images install the same pinned Alpine OCR packages; runtime remains non-root. The ten-minute attempt deadline belongs to the upcoming batch coordinator.

This is an internal reader. The upload interface initially stores originals in `WAITING`; F2-06 connects the readers to internal validation; F2-07 persists attempts and progress, with complete XLSX publication implemented in F2-08. Receipt extraction does not create financial transactions.

Run the complete Java suite and actual OCR reference checks:

```bash
python3 scripts/verify_receipt_ocr.py
```

The verifier requires Docker and the local synthetic F2-01 corpus. It checks the approved hashes and fields for S02/S03/S04/S06, a JPEG alias, and the unreadable S08. It also runs F2-04 references and all Java regressions, then repeats OCR reference checks in the final runtime image without network access and without root. Controlled subprocess tests cover timeout, interruption, sanitized errors, cleanup, multipage documents, and rendering limits. Reports and the review page are written to Git-ignored `docs/tests/F2-05/`; existing application services and data are preserved. On December 5, 2026, **115/115 Java tests** passed, including **19 OCR reader cases** and all 96 existing regressions. All six OCR reference results were reproduced in the final runtime image.

To review the results after successful verification:

```bash
python3 -m http.server 42125 --bind 127.0.0.1 --directory docs/tests/F2-05
```

Open the [F2-05 test review](http://127.0.0.1:42125/). The owner approved the F2-05 tests on December 5, 2026. The 14th commit, `6fdceec` (`feat: read scanned receipts and images with local OCR (F2-05)`), has been pushed to `main`.

## Receipt field validation and failure classification (F2-06)

The internal `ReceiptValidator` reads text PDFs with the existing PDF reader and routes scanned PDFs and images through local OCR. It validates the same candidates for every format and preserves the original UUID, filename, and SHA-256. Accepted results contain a calendar date, an exact `BigDecimal` with two decimal places, and the normalized issuer name. Rejected documents expose field-specific issues and no exportable fields.

Issue dates must use `DD/MM/YYYY`, exist in the calendar, have a year from 0001 to 9999, and be on or before today according to the injected application clock (`America/Sao_Paulo` by default). Due dates do not substitute for issue dates. Amounts accept Brazilian notation such as `80`, `80,0`, `80,00`, `1234,56`, or `1.234,56`, with an optional `R$` prefix. Invalid grouping, decimal points, zero/negative amounts, letters, and more than two decimal places are rejected without rounding. The labeled final total takes precedence over subtotal, cash tendered, and change. Issuer whitespace is normalized while spelling, accents, case, and punctuation remain intact; customer names do not substitute for an identified issuer.

Missing/blank fields use `MISSING`, invalid candidates use `INVALID`, and conflicting valid candidates use `AMBIGUOUS`. Equivalent amounts, dates, and normalized issuer names are accepted. An invalid or empty candidate is never silently discarded to accept another. Corrupt/incompatible or unreadable documents are content failures and require a new upload. OCR availability/process/timeout failures and local read failures are technical; interruption remains separately identifiable and preserves the thread interruption flag. Both technical failures and interruptions indicate reprocessing, subject to original availability in the upcoming persisted workflow. Messages omit candidate values and parser diagnostics.

`BatchResult` makes an empty batch or any batch containing a failed document ineligible for export and returns no partial export list. A batch containing both content and technical errors requires a new upload. A fully validated batch becomes eligible for export. F2-07 persists attempts and progress, and F2-08 generates and durably publishes the complete XLSX before marking the batch completed. Reprocessing follows in F2-09. No new endpoint, database migration, or financial transaction is introduced here.

Run the complete backend suite and all approved reference documents:

```bash
python3 scripts/verify_receipt_validation.py
```

The verifier requires Docker and the local synthetic F2-01 corpus. It checks all 15 source hashes, compares actual PDF/OCR validation against the expected results for six accepted and nine rejected documents, and verifies CA-04 eligibility and CA-05 whole-batch rejection without partial export. The future-date reference uses a fixed December 4, 2026 clock. All Java regressions, including F2-04/F2-05 reference checks, run offline. The 15 documents and two batch checks are repeated in the final runtime image without root or network access, with a read-only filesystem. Services, corpus, and personal editor settings are preserved. Evidence, report, and review page stay in Git-ignored `docs/tests/F2-06/`. On December 5, 2026, **184/184 Java tests** passed with no skipped cases, including **69 validation cases** and all 115 existing regressions. All 15 reference results and both batch checks matched in the final runtime image.

To review the local results after running the verifier:

```bash
python3 -m http.server 42126 --bind 127.0.0.1 --directory docs/tests/F2-06
```

Open the [F2-06 test review](http://127.0.0.1:42126/). The owner approved the F2-06 tests on December 5, 2026. The 15th commit, `43f713c` (`feat: validate receipt fields and classify batch failures (F2-06)`), has been pushed to `main`. The approved results are 184/184 Java tests, all 15 reference documents, and both batch eligibility checks reproduced in the final runtime image.

## Receipt attempts and progress (F2-07)

After a complete upload, a single local worker automatically reads waiting batches in upload order. Migration V7 stores attempt UUIDs, start/end instants, stage, current original UUID, document progress, validated fields, and field-specific problems. The interface refreshes active or queued batches every two seconds and shows **Aguardando**, **Em processamento**, **Falhou**, or **Interrompido**. Reloading the page retrieves the persisted history. **Concluído** now confirms a complete spreadsheet durably published by F2-08.

F2-08 continues successful reading through `GENERATING` and `PUBLISHING` in the same active attempt. Only confirmed publication marks the attempt and batch `COMPLETED`. Previously stored `VALIDATED` / `AWAITING_PUBLICATION` readings are automatically published using their saved fields, even if the originals have expired. No financial transaction is created. Content failures identify the original filename and affected field and require a corrected new upload. Technical failures and interruptions show separate guidance; the F2-09 reprocessing action requires unexpired originals.

Each claim is atomic, checks original availability and expiry, and allows only one active attempt per batch. Processing uses short transactions around progress and results, without holding a database transaction open during OCR. Active attempts protect originals from cleanup even if their seven-day deadline passes during reading. An attempt has a ten-minute deadline; cancellation interrupts the reader and prevents late results from replacing a terminal status. Abandoned attempts are marked interrupted on startup before cleanup. Crash/publication recovery checks are described in F2-10 below.

`GET /api/receipt-batches` includes `attempts` with UUID, status, stage, timestamps, current original UUID, processed count, action, sanitized cause and issues. Extracted fields and document bytes remain internal. Technical log events contain only controlled stage/cause codes and attempt/original UUIDs, without filenames, extracted values, receipt text, credentials, exception messages, or reader stack traces. This coordinator targets the approved single local application instance.

Run the isolated PostgreSQL checks (the backend image build also runs Java tests):

```bash
python3 scripts/verify_receipt_processing.py --keep
```

The verifier uses only the approved synthetic corpus, a separate Compose project and disposable volume. `--keep` preserves the local test instance for browser review; its address and sanitized results are saved under Git-ignored `docs/tests/F2-07/`. Without `--keep`, it removes its test containers and volume. On December 5, 2026, **187/187 Java tests**, **129/129 Angular tests**, **61/61 PostgreSQL checks**, **109/109 upload regressions**, and **20/20 environment checks** passed; the frontend build is **223.42 kB**. The complete 15-document PDF/OCR reference suite and both batch checks were also repeated successfully in the final runtime without root or network access. Evidence is in the local [F2-07 report](docs/tests/F2-07/report.md). The owner approved the F2-07 tests on December 5, 2026; the 16th commit, `5e36776` (`feat: persist receipt attempts and show processing progress (F2-07)`), has been pushed to `main`.

## Complete receipt spreadsheets (F2-08)

A fully validated batch automatically produces one XLSX worksheet named **Comprovantes**, with one row per document in upload order and the columns **Data**, **Valor**, **Nome**, and **Arquivo de origem**. Dates are calendar dates stored as typed Excel dates; amounts are numeric BRL cells with two decimal places. Issuer and original filename are literal text, including leading `=`, `+`, `-`, or `@`; they never become formulas. The header is frozen and the columns support filtering.

The exporter checks Excel's numeric and date limits before conversion: amounts must preserve exact cents and fit within 13 integer digits plus two decimal places; dates must be between 1900 and 9999. Values outside those bounds fail the entire batch with the original file and field identified, without rounding or truncation. These limits apply to XLSX export and leave financial transaction amounts unchanged. See [Microsoft's Excel limits](https://support.microsoft.com/en-us/excel/excel-specifications-and-limits).

Migration V8 stores a single spreadsheet per batch, with its publishing attempt, bytes, SHA-256, size, row count, publication instant, and expiry. One PostgreSQL transaction saves the complete bytes and marks the attempt and batch **Concluído**. Pending bytes are invisible to other connections. Content errors, generation failures, and publication failures expose no partial download; technical causes appear as controlled messages. The ten-minute attempt deadline and terminal-state checks also cover generation and publication.

In **Comprovantes**, choose **Baixar planilha XLSX** on an available completed batch. The interface displays its separate expiry and handles download failure without leaving the page. `GET /api/receipt-batches/{id}/spreadsheet` verifies the batch, its completed publishing attempt, persisted result, and server-side expiry. It returns the confirmed bytes as an XLSX attachment with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Unknown batches return 404, invalid UUIDs 400, incomplete/failed batches 409, expired spreadsheets 410, and database unavailability 503. Access follows the approved local single-user mode: API and interface bind only to loopback, with no cross-origin read permission.

`GET /api/receipt-batches` now includes `spreadsheet` metadata or `null`, without returning document contents or extracted fields. Spreadsheets remain available for exactly 168 hours after publication, independently of the originals. New downloads at or after expiry are rejected even before physical cleanup. A download authorized before expiry may finish. Startup and hourly cleanup remove expired bytes while preserving metadata and deadlines; expired originals do not invalidate an available spreadsheet. Repeated downloads, queries, and restarts reuse the same confirmed bytes and do not extend retention.

Run the isolated acceptance checks and keep the synthetic application available for review:

```bash
python3 scripts/verify_receipt_spreadsheets.py --keep
```

The verifier checks CA-04/CA-05, XLSX cell types and exact values, literal formula-like text, failure during generation, rollback after inserting spreadsheet bytes, visibility before commit, migration of pending validated readings, retention independence, and persistence after service recreation. It uses a separate Compose project and disposable volume; local evidence and a downloadable synthetic XLSX are saved under [docs/tests/F2-08/](docs/tests/F2-08/report.md). Without `--keep`, the verifier removes its own containers and volume. On December 5, 2026, **198/198 offline Java tests**, **2/2 Java/PostgreSQL tests**, **134/134 Angular tests**, **78/78 F2-08 acceptance checks**, **61/61 processing regressions**, **109/109 upload regressions**, and **20/20 environment checks** passed. All **15/15 reference documents** and CA-04/CA-05 matched the final runtime without root/network access; the frontend build is **226.12 kB**. Browser review confirmed download with an identical SHA-256 and no console errors. The [local test review](http://127.0.0.1:42128/) links to the synthetic application and CA-04 workbook. The owner approved the F2-08 tests on December 5, 2026 and authorized the 17th commit and GitHub push to `main`. Reprocessing is implemented in F2-09 below; crash-recovery checks are described in F2-10.

## Receipt reprocessing (F2-09)

In **Comprovantes**, choose **Reprocessar** for a technical failure or interruption while every original remains available. The same batch returns to **Aguardando**; the worker creates a new attempt and reads **all files again**, preserving the previous attempts, issues, upload deadline, and original identities. Queued batches do not reserve bytes: expiry and byte availability are checked again before reading. Content errors require a corrected new upload. Expired or unavailable originals also require a new upload.

`POST /api/receipt-batches/{id}/reprocess` requires `X-Receipt-Reprocess: 1` and a JSON body `{"attemptId":"<observed-attempt-UUID>"}`. The observed attempt identifies the request. Under a batch row lock, an eligible current failure is queued with HTTP 202. Parallel calls, retries while queued/processing, and repeats after a later attempt return HTTP 200 with the current batch, without starting another attempt. If that later attempt also fails, reprocessing it requires its own UUID. Unknown batches return 404; missing/malformed identities return 400; an attempt from another batch or a content failure returns 409; expired/unavailable originals return 410. Responses do not permit caching. The existing atomic claim and unique active-attempt index still enforce at most one active attempt per batch; one confirmed spreadsheet remains enforced by its batch primary key.

A completed batch returns its existing available spreadsheet metadata without reading originals or regenerating bytes, including when originals have expired. An expired spreadsheet requires a new batch and does not extend either retention period. After a failed or uncertain request, the interface requires **Atualizar lista** before another action; the refreshed history shows whether the request was accepted. An older list response cannot replace the newer accepted state. Financial transactions remain independent.

Run the isolated reprocessing checks and preserve the synthetic review instance:

```bash
python3 scripts/verify_receipt_reprocessing.py --keep
```

On December 5, 2026, **92/92 F2-09 PostgreSQL checks**, **141/141 Angular tests**, **198/198 offline Java tests**, **2/2 Java/PostgreSQL tests**, **61/61 processing regressions**, and **78/78 spreadsheet regressions** passed. All **15/15 reference documents** and CA-04/CA-05 matched the final runtime without root/network access; the frontend build is **228.80 kB**. Browser review confirmed reprocessing through a new completed attempt, preserved failure history, available download, and correct recovery guidance, with no console errors or warnings. A separate eligible batch remains available for manual testing. The full financial integration suites were not repeated; transaction/report Java tests and financial-state preservation checks passed.

Results are saved locally under [docs/tests/F2-09/](docs/tests/F2-09/report.md). Open the [local test review](http://127.0.0.1:42129/) or the [synthetic application](http://127.0.0.1:33609/#receipts). The 17th commit, `cd29d90`, already contains F2-08. The owner approved the F2-09 tests on December 5, 2026; the 18th commit, `91c4dc8`, has been pushed to `main`. Crash-recovery acceptance follows below.

## Receipt crash recovery (F2-10)

Startup recognizes abandoned attempts in `READING_VALIDATING`, `GENERATING`, or `PUBLISHING` before original cleanup. The same attempt becomes **Interrompido**, preserving its identity, stage, progress, current document, and start time while recording its finish time and `PROCESS_STOPPED` cause. Recovery changes the attempt and batch atomically; repeating startup preserves the recorded interruption. Available originals keep their bytes and original expiry, allowing **Reprocessar** to read the entire batch in a new attempt.

An XLSX generated or inserted before publication commits remains unavailable. A crash rolls back the candidate; late work from an interrupted attempt cannot publish it. Once publication commits, recovery preserves **Concluído** and the same publishing attempt, spreadsheet bytes, SHA-256, and retention deadline. Losing the response does not trigger another publication. Previously completed batches remain available within their independent retention, including after container recreation. The existing recovery and transaction boundaries implement this contract without a new migration or queue.

Run the isolated checks and keep the synthetic application for review:

```bash
python3 scripts/verify_receipt_recovery.py --keep
```

The verifier requires Docker and the local synthetic F2-01 corpus. It kills the backend with `SIGKILL` during partial PDF/OCR reading and after inserting a complete candidate before commit. For the asynchronous publication flow, a local HTTP intermediary holds and discards a completed poll response, allowing the backend to crash before any response reaches the client. Checks cover original hashes, blocked intermediate downloads, complete reprocessing, preserved history, identical confirmed downloads, unchanged financial data, and service recreation. Java/PostgreSQL cases also cover all three abandoned stages, recovery rollback and retry, repeated startup, and late publication. `--keep` leaves a genuinely crash-recovered batch for manual testing; without it, only the verifier's containers and volume are removed.

Evidence, downloadable synthetic workbooks, and the review page are saved under [docs/tests/F2-10/](docs/tests/F2-10/report.md). On December 5, 2026, **91/91 F2-10 acceptance checks**, **7/7 Java/PostgreSQL tests**, **198/198 offline Java tests**, **92/92 reprocessing regressions**, and **141/141 Angular tests** passed; the frontend build is **228.80 kB**. All **15/15 reference documents** and CA-04/CA-05 matched the final runtime without root or network access. The complete financial integration suites were not repeated; financial Java tests and unchanged ledger/report checks passed. Open the [local test review](http://127.0.0.1:42130/) or the [synthetic application](http://127.0.0.1:34397/#receipts), which includes an interrupted batch for manual reprocessing. The owner approved the F2-10 tests on December 5, 2026 and authorized the `.gitignore` review, 19th commit, and GitHub push to `main`. The 18th commit, `91c4dc8`, is the publication base. Full Phase 2 acceptance remains F2-11.

## Receipt limits, retention, and tool proof (F2-02)

The owner confirmed the following inclusive limits. F2-03 applies the upload limits and original retention below; processing and spreadsheet rules apply in the subsequent stages.

| Resource | Accepted limit | Above the limit |
| --- | --- | --- |
| Files per batch | 1–10 | Reject the whole upload; empty batches are invalid. |
| Bytes per file | 10 MiB (10,485,760 bytes), nonempty | Reject before content extraction. |
| Bytes per batch | 50 MiB (52,428,800 bytes), sum of file contents | Reject the whole upload; multipart overhead is excluded from this sum. |
| Pages per PDF | 1–10, including blank pages | Reject the whole document without truncating it. |

For example, exactly 10 MiB is allowed; one additional byte is rejected. Five 10 MiB files reach the batch limit; adding one byte exceeds it. Real format detection and decoding must agree with the allowed format. Encrypted or corrupt PDFs and incompatible files are rejected. A multipage file still represents one receipt and one spreadsheet row. Future readers must also bound decoded images/rendered pages to 20 million pixels, process one page at a time, and enforce a 30-second OCR timeout and a ten-minute attempt deadline.

Originals remain available for **seven 24-hour periods after durable confirmation of the complete upload**. A published spreadsheet remains available for **seven 24-hour periods after durable publication**, independently of the originals' expiry. Deadlines are persisted as UTC instants and displayed in the application's time zone. At the exact deadline, the resource is expired. Queries, restarts, and retries do not extend either deadline.

An attempt may reserve originals only before their expiry. Files already reserved by an active attempt remain protected until it finishes or is recognized as interrupted, even if the deadline passes during processing. Waiting batches do not reserve files. An attempt that finishes after the originals expire may still publish a result with its own seven-day period. On restart, interrupted attempts release their reservations before cleanup. A download authorized before expiry may finish; new requests at or after expiry are rejected. Cleanup runs on startup and hourly, deleting expired bytes without active reservations; access expires immediately even if physical deletion must be retried.

The receipt interface already shows original availability deadlines and **Originais expirados. Envie os arquivos novamente.**, with backend enforcement. Spreadsheet availability and **Planilha expirada. Envie um novo lote para gerar outra.** are implemented in F2-08. Technical failures can be reprocessed only while originals are available; content errors require a new upload. Completed batches reuse the same published spreadsheet within its retention. Expired originals do not invalidate an unexpired spreadsheet; an expired spreadsheet requires a new batch.

The selected tools are [Apache PDFBox 3.0.8](https://pdfbox.apache.org/download) for PDF text, page counting, and rendering; [Tesseract 5.5.2](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html) with the Portuguese model, invoked locally through Java `ProcessBuilder`; and [Apache POI 6.0.0](https://poi.apache.org/download.html), using XSSF for XLSX. The isolated proof runs on Java 25 and Alpine, like the backend, with pinned Maven dependencies and OCR packages. No external OCR service or additional application service is required. The application uses PDFBox, Tesseract, and POI in their respective processing stages.

Run the proof with Docker. It requires the local synthetic F2-01 corpus and manifest, which remain excluded from Git:

```bash
python3 scripts/verify_receipt_toolchain.py
```

The script builds only `scripts/receipt-toolchain/`, verifies all 15 source hashes, and runs without network access as a non-root user, with read-only inputs and limited resources. It checks PDF text and Portuguese OCR tokens in all six accepted fixtures, the absence of readable text in the deliberately degraded fixture, PDF page counts of ten and eleven, and generation/reopening of an XLSX with three rows and typed dates, amounts, and literal text. **62/62 checks passed; the owner approved the F2-02 tests on December 5, 2026.** The local [report](docs/tests/F2-02/report.md) and [evidence](docs/tests/F2-02/evidence.json) record versions, the Portuguese model fingerprint, image identity, and artifact hashes.

This proves tool compatibility. The demonstration spreadsheet is populated from the CA-04 expected values; it does not claim application field extraction or complete batch acceptance. Upload limits, original expiry, and upload recovery are implemented in F2-03; processing and spreadsheet recovery follow in the subsequent stages. F2-08 checks XLSX numeric precision before publication; the proof covers the reference amounts and does not establish exact cents for arbitrary magnitudes.

To review the local evidence and download the demonstration workbook:

```bash
python3 -m http.server 42122 --bind 127.0.0.1 --directory docs/tests/F2-02
```

Open the [F2-02 test review](http://127.0.0.1:42122/). The review serves only synthetic proof artifacts and does not access the database.

## Verification

```bash
# Frontend: a compatible Node.js version and npm; no containers required.
cd frontend
npx --yes npm@11.21.3 ci
npm test
npm run build
cd ..

# Integration: each script creates and removes an isolated Docker project with fictitious data.
python3 scripts/verify_environment.py
python3 scripts/verify_categories.py
python3 scripts/verify_transactions.py
python3 scripts/verify_idempotency.py
python3 scripts/verify_transaction_listing.py
python3 scripts/verify_transaction_mutations.py
python3 scripts/verify_monthly_report.py
python3 scripts/verify_category_report.py
python3 scripts/verify_phase_one.py
```

The environment checks cover clean initialization, connectivity, Flyway V1/V2/V3/V4/V5/V6/V7/V8, direct and proxied API access, local-only ports, persistence after restart/recreation, and database failure/recovery. Category checks cover creation, listing, renaming with a stable identity, API validation, and failure recovery with real PostgreSQL. Transaction checks cover income of R$ 1,000.00 and an expense of R$ 80.00, field errors, rejection without partial writes, exact decimals, restart/recreation, and failure/recovery. Java tests run during the Docker backend build, including a UTC date rollover that still belongs to the previous day in São Paulo.

F1-05 checks cover concurrent requests with the same key, conflicts for each field, identical data with a new identity, an HTTP response discarded after persistence, migration with existing records, and recovery after failures/restarts/recreation. Each script removes only its own Compose project and disposable volume, preserving build images shared with the main environment.

F1-06 checks cover all combinations of month, year, type, and category using fictitious records from multiple years, month/year boundaries, same-day ordering, leap day, exact decimals, empty results, malformed filters, historical category renaming, local port restrictions, restart, and database failure/recovery. Angular tests also check filter application/clearing, safe text rendering, distinct loading/empty/error states, and automatic refresh after a confirmed creation while retaining applied filters.

F1-07 checks cover editing every field with exact decimals and a stable identifier, movement between filtered periods/categories, backend validation, missing records, populated V5 migration, and deletion. Real PostgreSQL triggers inject failures after update/delete but before commit to prove that the entire previous record remains available. The suite also checks creation rollback, database outage/recovery, restart/recreation, legacy entries, and original creation replays after edits/deletion. Angular tests cover editor prefilling, validation, cancellation, confirmation, repeated clicks, errors, and refreshing the ledger with the applied filters.

F1-08 checks cover the November 2025 acceptance totals, moving an expense into December, deletion to an empty month, exact `0.10 + 0.20`, negative and balanced months, leap day and period boundaries, amounts above JavaScript's safe integer range, invalid periods, real rollback before commit, creation receipt replays, database failure/recovery, restart, and container recreation. Angular tests cover period initialization from the backend calendar, filtering, exact BRL, empty/error/loading states, retry, cancellation of obsolete requests, and navigation refresh.

F1-09 checks cover multiple categories and both transaction types, reconciliation with monthly totals, exact cents and large amounts, categories with identical names, period boundaries, historical renaming, changes in date/category/type/value, deletion, rollback before commit, original receipt replays, empty periods, database failure/recovery, restart, and container recreation. Angular tests cover separate category columns, exact BRL, safe name rendering, shared period selection, refresh/navigation, and hiding stale groups on failure.

F1-10 checks the complete Phase 1 acceptance flow with real PostgreSQL: category creation/renaming, combined ledger filters, the R$ 1,000.00 income and R$ 80.00 expense with a R$ 920.00 November balance (CA-01), moving the expense to December and deleting it (CA-02), invalid amounts and impossible/future dates (CA-03), and rollback after an injected failure before commit (CA-08). It also verifies local port bindings, creation receipt replays after deletion, database failure/recovery, and the same categories, ledger, and reports after restarting and recreating all three services. Browser validation covers the corresponding user flow in a separate disposable instance. The hosted cross-account scenario does not apply to the confirmed local, single-user mode. Receipt upload and internal PDF/OCR field validation are available in F2-03–F2-06; persisted processing is available in F2-07, and complete XLSX publication/download is available in F2-08.

Each local test suite has a dedicated directory: `docs/tests/<test-name>/`, such as `docs/tests/F1-05/report.md` and `docs/tests/F1-05/evidence.json`. Scripts create their evidence directory if needed. Results are recorded in the local [STATUS](docs/STATUS.md) and [Phase 1 acceptance report](docs/tests/F1-10/report.md); known limitations are in [ERRORS](docs/ERRORS.md). The local [security review](docs/tests/F1-02-security/report.md) records dependency, secret, image, and local endpoint checks.

## Version control and project conventions

Commit messages and this README must be written in English. Use a descriptive commit subject that explains the change, such as `feat: prevent duplicate transaction submissions (F1-05)`. Keep each test suite's report and evidence together under `docs/tests/<test-name>/`.

Code may be pushed to GitHub after the project owner approves each stage's tests, as instructed on December 4, 2026. The application, database, financial data, and personal files remain local. `.env`, credentials, dependencies, build outputs, runtime data, and `docs/` are excluded from Git. Publishing source code does not authorize deploying or exposing the services.

Direct dependency versions are declared in `pom.xml` and `package.json`, with an npm lockfile. References: [Spring Boot compatibility](https://docs.spring.io/spring-boot/system-requirements.html), [Angular compatibility](https://angular.dev/reference/versions), [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/), and [PostgreSQL 18 persistence](https://docs.docker.com/guides/postgresql/immediate-setup-and-data-persistence/).
