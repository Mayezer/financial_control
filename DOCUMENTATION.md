# Financial Control Documentation

Financial Control manages one person's finances and automates receipt reading. The application runs locally. Its two modules share the infrastructure but do not create or change each other's records.

## Product overview

The financial module records income and expenses, provides a transaction ledger, supports corrections, and calculates monthly and category totals. Monthly reports can be downloaded as PDF files and shared manually with an accountant.

The receipt module accepts files, extracts each document's fields, and publishes a complete XLSX workbook. Uploading or reprocessing a receipt does not create a financial transaction. Receipt exports do not change monthly financial reports.

The interface is in Brazilian Portuguese and the currency is BRL. The application calendar defaults to `America/Sao_Paulo`, configured through `APP_TIME_ZONE`.

## Getting started

1. Install Docker with Docker Compose and clone the repository.
2. Create `.env` from `.env.example` if it does not already exist. Preserve existing configuration.
3. Set a strong password in `POSTGRES_PASSWORD`.
4. Run `docker compose up --build -d --wait`.
5. Open the [local interface](http://127.0.0.1:4200).
6. Create your first category and record an income or expense transaction.

The application has no registration or login. The approved mode is single-user: anyone with access to the local operating-system session can use the interface and API. Published ports bind to `127.0.0.1`; the database stays on the internal Compose network without a published port. Pushing source code to GitHub does not publish the application or its data.

## Navigation and appearance

The hamburger button opens or collapses the menu. On small screens, it opens a drawer with the same sections. Selecting a section, clicking outside the drawer, or pressing Escape closes it. Keyboard focus stays inside the drawer while it is open and returns to the menu button when it closes.

The theme control switches between light and dark. The choice is saved in `localStorage` under `financial-control-theme`; without a saved choice, the application follows the system preference. If browser storage is blocked, the control still works during the session.

Progress indicators accompany loading, uploads, document reading, and PDF generation. The receipt progress bar shows how many documents have been checked, without estimating a processing duration. Animations respect the system's reduced-motion preference.

The **Novo lançamento** form and **Extrato financeiro** ledger use the same available content width. On small screens, form fields stack vertically and wide ledger tables scroll within their own container.

## Financial rules

### Categories

The category list starts empty. Create a category before recording a transaction. Category names cannot be empty or contain only whitespace.

Renaming a category preserves its identifier and transaction links. The current name appears in the ledger and reports, including past periods. Categories with identical names remain separate by identifier. Category deletion is outside the current scope.

### Transactions

Each transaction has a type, positive amount, existing category, movement date, and optional description.

- `INCOME` represents income; `EXPENSE` represents an expense.
- The amount must be greater than zero and have at most two decimal places. Invalid inputs are never implicitly rounded.
- The form accepts a comma or period as the decimal separator, without thousands separators.
- The date must exist and be on or before today in the application time zone.
- The backend repeats the validation even when the form has already validated the input.
- Confirmed creation uses `Idempotency-Key` to prevent duplicate processing of the same request.
- Confirmed edits and deletions update the ledger and subsequent reports. Failures before commit roll back the operation.

The ledger combines month, year, type, and category filters. An empty result is distinct from a failed query. Forms preserve their fields when saving fails.

### Monthly reports

The initial period comes from the backend calendar. Totals use the movement date and current saved transactions for the selected month. The balance is income minus expenses; it does not carry balances forward from earlier months.

Category groups use the same data and exact arithmetic. An empty month shows zero totals and an explicit message. A month with transactions and a zero balance remains distinct from an empty month.

### Exporting a PDF for your accountant

1. Open **Relatório mensal** (monthly report).
2. Choose the month and year, then select **Consultar período** (apply period).
3. Check the displayed period and totals.
4. Select **Baixar relatório em PDF** (download report as PDF).
5. Share the downloaded file through your preferred channel.

Files are named `relatorio-mensal-YYYY-MM.pdf`. The PDF includes income, expenses, and balance; category totals; and an itemized list with date, type, category, description, and amount. Empty months can also be exported.

The download uses the period displayed in the report. Editing filters without applying them does not change the exported period. Each export queries the current saved data when requested; a change confirmed after loading the screen appears in the next PDF. Summary and transaction queries run in one `REPEATABLE_READ` transaction.

The PDF uses A4 pages, an embedded font, accented text, wrapping for long fields, repeated table headers, and page numbering. Amounts use `BigDecimal`. Characters unavailable in the font are represented by their Unicode code point in brackets, preserving the information. The PDF appearance is independent of the interface theme.

Downloading does not send email, connect an accounting account, or transmit the report to third parties. The report does not include fiscal identification information that has not been registered in the application.

## Receipts and workbooks

### Supported documents

The application accepts text PDFs, scanned PDFs, JPG/JPEG, and PNG. The initial scope covers simple Portuguese-language receipts in BRL, with one receipt per file. Each document must identify:

| Field | Rule |
| --- | --- |
| Issue date | An explicit, valid date that is not in the future according to the application calendar. A due date does not replace the issue date. |
| Total amount | The positive, exact total paid, with at most two decimal places. Subtotal, change, and cash tendered do not replace it. |
| Issuer | The issuing business or establishment, preserving spelling and accents while normalizing whitespace. |

Missing, invalid, or conflicting fields identify the affected document and field. Unreadable files require a legible replacement. A customer name does not replace the issuer.

### Limits

| Resource | Inclusive limit |
| --- | --- |
| Files per batch | 1–10 |
| Size per file | 1 byte–10 MiB |
| Total file contents | 50 MiB, excluding the multipart envelope |
| Pages per PDF | 1–10 |
| Pixels per image or rendered page | 20 million |
| Timeout per OCR process | 30 seconds |
| Attempt deadline | 10 minutes |

The backend checks extension, signature, and actual structure. The declared MIME type alone does not prove a file's format. Corrupt, encrypted, empty, or incompatible files reject the entire upload. Exceeding a limit does not truncate the document.

### Batch lifecycle

```mermaid
stateDiagram-v2
    [*] --> Waiting: upload confirmed
    Waiting --> Processing
    Processing --> Completed: complete workbook published
    Processing --> Failed: content or technical error
    Processing --> Interrupted: crash or deadline
    Failed --> Waiting: eligible reprocessing
    Interrupted --> Waiting: eligible reprocessing
```

An upload confirms all original files in one transaction. The local worker reserves one active attempt per batch and reads every file. Text PDFs use PDFBox; images and PDFs without embedded text use local Tesseract with Portuguese language data.

A batch becomes **Concluído** (completed) only after every file passes validation and the XLSX is durably published. The workbook has the columns **Data** (date), **Valor** (amount), **Nome** (issuer), and **Arquivo de origem** (source filename), with one row per document. Date and amount cells have their corresponding types. Names are literal text without executable formulas.

A single content error blocks the entire workbook. The interface asks for a corrected upload. Technical failures and interruptions allow **Reprocessar** (reprocess) while the originals remain available. A new attempt reads the entire batch and preserves its history.

Parallel or repeated requests do not create two active attempts. After completion, the published workbook is reused while available. On startup after a crash, abandoned attempts become interrupted; uncommitted candidates remain unavailable. A confirmed workbook is preserved after restart.

### Retention

Originals remain available for 168 hours after confirmed upload. Workbooks have an independent 168-hour deadline after publication. The backend clock enforces each deadline before physical cleanup removes the bytes.

Active attempts protect originals currently in use. Cleanup runs on startup and hourly, removes eligible expired bytes, and preserves metadata and original deadlines. Refreshing the page does not recover expired files. The interface requests a new upload when needed.

## Architecture

| Component | Responsibility |
| --- | --- |
| Angular | Forms, filters, navigation, themes, state presentation, and downloads. |
| Nginx | Serve the compiled application and forward same-origin `/api` requests to the backend. |
| Spring Boot | Validate requests, manage transactions, query reports, and expose local downloads. |
| Receipt worker | Reserve batches, read and validate documents, and publish complete results. |
| PostgreSQL | Store categories, transactions, request identities, originals, attempts, and XLSX workbooks. |
| Flyway | Apply versioned migrations V1–V8. |

Money uses PostgreSQL `numeric` and Java `BigDecimal`. The API returns decimal strings, and the interface formats them without floating-point conversion. Financial dates use `LocalDate` and JSON `YYYY-MM-DD`.

PDF export reuses PDFBox, already used for receipts; it does not depend on a remote library or browser printing. XLSX generation uses Apache POI. OCR and processing run locally.

### Repository structure

```text
backend/          Java API, processing, exporters, migrations, and tests
frontend/         Angular application, styles, brand assets, and tests
scripts/          Integration verifiers with disposable environments
database/         Project PostgreSQL image
compose.yaml      Services, networks, health checks, and persistent volume
DOCUMENTATION.md  Product, API, and operations guide
README.md         Project overview and quick start
```

`docs/` holds local planning, decisions, and evidence and is excluded from Git. `.env`, installed dependencies, builds, dumps, keys, and credential files are also ignored.

## API reference

All paths below use the `/api` prefix. The API applies the same local-access restrictions as the interface.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/actuator/health/readiness` | Database connection readiness. |
| GET / POST | `/categories` | List or create categories. |
| PUT | `/categories/{id}` | Rename an existing category. |
| GET | `/transactions/context` | Backend calendar date and time zone. |
| GET / POST | `/transactions` | List or create transactions. |
| PUT / DELETE | `/transactions/{id}` | Edit or delete a transaction. |
| GET | `/reports/monthly?month=11&year=2025` | Period summary and category totals. |
| GET | `/reports/monthly/pdf?month=11&year=2025` | Download the period's PDF, including transactions. |
| GET / POST | `/receipt-batches` | List recent batches or upload originals. |
| POST | `/receipt-batches/{id}/reprocess` | Reprocess the observed attempt. |
| GET | `/receipt-batches/{id}/spreadsheet` | Download an available complete XLSX. |

Transaction creation requires a UUID in `Idempotency-Key`. Uploads use multipart parts named `files` and the header `X-Receipt-Upload: 1`. Reprocessing uses `X-Receipt-Reprocess: 1` and a body of `{"attemptId":"UUID"}`. Receipt headers prevent submissions from cross-origin HTML forms; external CORS is not enabled.

Both month and year are required for monthly reports and PDFs: month 1–12, year 1–9999. Invalid periods return HTTP 400. PDF downloads use `application/pdf`, `Content-Disposition: attachment`, `Cache-Control: no-store`, and `X-Content-Type-Options: nosniff`.

Database or generation failures return a sanitized message and HTTP 503. XLSX downloads return 409 for an incomplete result, 410 for an expired workbook, and 404 for an unknown batch. Originals have no download endpoint. Listing responses do not expose document bytes or raw extracted text.

## Development and verification

The stack uses Java 25, Spring Boot 4.2, Angular 22, TypeScript 6, and PostgreSQL 18. The declared package manager is npm 11.21.3 with Node.js 22.

```bash
cd frontend
npx --yes npm@11.21.3 ci --no-audit --no-fund
npm test
npm run build
```

The backend Dockerfile runs ordinary Java tests during the build. Integration scripts enable conditional checks requiring the reference corpus or a real database.

```bash
docker build --target build -t financial-control-tests backend
python3 scripts/verify_final_polish.py --keep
python3 scripts/verify_phase_two.py --keep
```

The final-polish verifier requires Docker and Poppler. It creates a separate database with synthetic data and checks empty and populated monthly PDFs, pagination, exact amounts, accents, validation, updates, database unavailability, and persistence. Generated PNGs allow every page to be inspected.

Complete receipt acceptance requires the approved synthetic corpus in local `docs/tests/F2-01/` and the F2-02 fixtures. It repeats upload limits, reading, publication, retention, reprocessing, crashes, Java tests, Angular tests, and the production build. The corpus's fixed reference clock is separate from the application's live calendar.

Each verifier uses its own Compose project and volume. Without `--keep`, it removes only its test instance. With `--keep`, it prints a review URL. Evidence is saved under `docs/tests/<stage>/`. Never point these verifiers at a personal database.

## Operations and backup

Check service status and health:

```bash
docker compose ps
docker compose logs --tail=100 backend
```

`docker compose stop` and `docker compose start` stop and resume services. `docker compose down` keeps the named volume. Removing volumes deletes the corresponding database; preserve the volume when upgrading or recreating a personal environment.

The database contains financial records, retained originals, and published workbooks. A PostgreSQL backup includes this information. Keep backups private and test restoration in a separate instance before relying on them.

Create a logical backup from the repository root:

```bash
docker compose exec -T database sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > financial-control.backup
```

The `.backup` file is ignored by Git. Store it securely. Restoration replaces or adds data depending on the options used; do not restore over a personal database without a current backup and a verified procedure. Changing the password in `.env` does not automatically change an initialized database's password.

### Troubleshooting

| Symptom | What to check |
| --- | --- |
| Interface does not open | Frontend status and availability of `FRONTEND_PORT` on loopback. |
| Connection unavailable | Backend/database health, credentials, and sanitized service logs. |
| PDF does not download | A valid applied period, backend availability, and a retry through the download button. |
| Upload rejected | Actual format, file size, quantity, pages, pixels, and integrity. |
| Receipt rejected by field | The identified document and field; correct the original and submit a new batch. |
| Attempt interrupted | Availability of originals and the Reprocessar action. |
| Workbook expired | Upload a new batch to generate a new result. |
| Theme choice does not persist | Browser local storage may be blocked; switching still works during the session. |

## Current scope

The project supports single-user local access, BRL, manually entered transactions, monthly reports and PDF export, and simple receipt extraction into XLSX. It does not include multiple accounts, bank synchronization, automatic ledger imports, public hosting, automatic accountant delivery, or support for every fiscal document family.

Code changes are verified before commit and GitHub push. The project owner approves each delivery's tests; the application and its data remain local after source publication.
