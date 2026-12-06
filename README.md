<p align="center">
  <img src="frontend/public/assets/financial-control.png" alt="Financial Control" width="88" height="88">
</p>

# Financial Control

**Personal finances, receipt processing, and shareable monthly reports — on your own computer.**

Financial Control is a local application for recording income and expenses, understanding monthly spending, and turning receipts into a complete Excel workbook. The interface is in Brazilian Portuguese, uses BRL, and supports light and dark themes.

[Getting started](#getting-started) · [Features](#features) · [Development](#development-and-tests) · [Project documentation](DOCUMENTATION.md)

## Features

- **Financial ledger:** income and expenses, editable categories, combined filters, corrections, and confirmed deletion.
- **Monthly reports:** exact income, expenses, balance, and category totals for the selected month.
- **PDF export:** download the displayed period's summary, category totals, and itemized transactions to share with your accountant.
- **Receipt automation:** read text PDFs, scanned PDFs, JPG/JPEG, and PNG with local Portuguese OCR.
- **Excel workbooks:** one row per validated receipt, with typed date and amount cells and the original filename.
- **Reliable recovery:** atomic storage/publication, persisted attempt history, one active attempt per batch, and safe reprocessing after technical failures or interruptions.
- **Comfortable navigation:** collapsible hamburger menu, mobile drawer, saved theme preference, keyboard controls, progress indicators, and reduced-motion support.

Receipt processing and financial entries are independent: uploading a receipt generates a workbook; it does not create a ledger entry.

## Technology

| Layer | Stack |
| --- | --- |
| Interface | Angular 22, TypeScript, CSS |
| API and processing | Java 25, Spring Boot 4.2 |
| Persistence | PostgreSQL 18, Flyway migrations |
| PDF and Excel | Apache PDFBox 3.0.8, Apache POI 6.0.0 |
| OCR | Tesseract 5.5.2 with Portuguese data |
| Runtime | Docker Compose, Nginx |
| Tests | JUnit, Vitest, Python integration verifiers |

## Getting started

Requirements: Docker with Compose support for `--wait`. The initial build needs internet access to download public images and dependencies.

1. Clone the repository and enter its directory.

   ```bash
   git clone git@github.com:Mayezer/financial_control.git
   cd financial_control
   ```

2. If `.env` does not exist, create the local configuration and set a strong database password.

   ```bash
   cp .env.example .env
   ```

   Edit `POSTGRES_PASSWORD` in `.env` before starting. If you already have a configuration, keep it.

3. Build and start the services.

   ```bash
   docker compose up --build -d --wait
   ```

4. Open [Financial Control](http://127.0.0.1:4200). Create a category, then record your first transaction.

The [readiness endpoint](http://127.0.0.1:8080/api/actuator/health/readiness) confirms database availability. This is a single-user application without an application login: the interface and API bind to `127.0.0.1`, and PostgreSQL has no published host port.

### Configuration

| Variable | Purpose | Default in the example |
| --- | --- | --- |
| `POSTGRES_DB` | Database name | `financial_control` |
| `POSTGRES_USER` | Database user | `financial_control` |
| `POSTGRES_PASSWORD` | Required local password | Set before starting |
| `APP_TIME_ZONE` | Calendar used for dates | `America/Sao_Paulo` |
| `FRONTEND_PORT` | Local interface port | `4200` |
| `BACKEND_PORT` | Local API port | `8080` |

## Everyday use

| Section | What you can do |
| --- | --- |
| **Categorias** | Create and rename categories. Renaming preserves their identity and updates historical display names. |
| **Lançamentos** | Record income/expenses in a full-width form aligned with the ledger; filter, edit, or delete saved entries. |
| **Relatório mensal** | Choose a month/year, view totals, and select **Baixar relatório em PDF**. |
| **Comprovantes** | Upload a batch, follow processing, download its complete XLSX, or reprocess an eligible interruption. |

The PDF is generated from current saved entries for the period displayed in the report. Draft filter changes take effect after **Consultar período**. Downloading does not email or upload the report anywhere.

### Receipt limits and retention

- 1–10 files per batch; up to 10 MiB per file and 50 MiB of file contents per batch.
- 1–10 pages per PDF; at most 20 million decoded pixels per image/rendered page.
- One receipt per file, in Portuguese and BRL, with an identifiable issue date, positive total, and issuer.
- Originals remain available for **168 hours after confirmed upload**; workbooks for **168 hours after publication**. The deadlines are independent.
- Every document must pass validation before download becomes available. A content error requires a corrected new upload; a technical failure or interruption can be reprocessed while originals remain available.

## Architecture and data

```mermaid
flowchart LR
    Browser[Local browser] --> UI[Angular / Nginx]
    UI --> API[Spring Boot API]
    API --> DB[(PostgreSQL)]
    API --> Reader[PDFBox / local Tesseract]
    API --> Export[PDF / XLSX generation]
```

Monetary values use PostgreSQL `numeric` and Java `BigDecimal`. JSON amounts are decimal strings; the interface formats them without floating-point conversion. Dates are calendar dates interpreted with the configured application time zone.

The PostgreSQL volume stores the ledger, receipt originals, attempt history, and published workbooks. Financial records survive restarts and container recreation. Credentials and generated financial/document files stay local and are excluded from Git.

## Development and tests

For frontend development checks, install the pinned dependencies with Node.js 22:

```bash
cd frontend
npx --yes npm@11.21.3 ci --no-audit --no-fund
npm test
npm run build
```

From the repository root, build the backend and run ordinary Java tests:

```bash
docker build --target build -t financial-control-tests backend
```

Run the PDF integration verifier with Docker and Poppler (`pdfinfo`, `pdftotext`, `pdftoppm`) installed:

```bash
python3 scripts/verify_final_polish.py --keep
```

It uses a separate Compose project and disposable PostgreSQL database, checks real PDF exports, and prints the review URL. Omit `--keep` to remove that test instance after verification.

The complete receipt acceptance verifier is:

```bash
python3 scripts/verify_phase_two.py --keep
```

Receipt reference checks require the approved synthetic corpus under local `docs/tests/F2-01/` and the F2-02 fixtures; those files are intentionally excluded from Git. Ordinary Docker tests skip checks requiring those fixtures or a live integration database. Integration evidence is kept under local `docs/tests/`.

## Operations

```bash
docker compose ps
docker compose logs --tail=100 backend
docker compose stop
docker compose start
```

`docker compose down` removes containers and keeps the named database volume. Keep that volume and a database backup when upgrading. See the [operations guide](DOCUMENTATION.md#operations-and-backup) for backup, recovery, and troubleshooting.

## Documentation

[DOCUMENTATION.md](DOCUMENTATION.md) covers the domain rules, architecture, API, PDF export, receipt lifecycle, tests, operations, and current scope in English. Planning files and detailed historical test reports under `docs/` remain local.

The PDF exporter embeds Liberation Sans; its [font license](backend/src/main/resources/fonts/LICENSE.txt) is included. Brand images were created for this project.
