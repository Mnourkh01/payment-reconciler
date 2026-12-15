# Design notes

## Shape

```mermaid
flowchart LR
    bank[Acquiring bank] -- settlement file --> inbox[(inbox/)]
    scheduler[Kestra / cron] -- POST /api/jobs/import-inbox --> app
    analyst[Analyst] -- dashboard, GraphQL --> app
    inbox --> app[Flask app]
    app --> parser[parser.py<br/>regex + control totals]
    parser --> engine[engine.py<br/>pure matching]
    engine --> db[(PostgreSQL)]
```

| Layer | File | Job |
|---|---|---|
| Parsing | `parser.py` | Regular expressions per record type, masked-card check, record count and per-currency control totals. No database. |
| Money | `money.py` | Decimal strings to integer minor units per ISO 4217 exponent. |
| Matching | `engine.py` | Pure function: our payments + settled records in, matched count and findings out. |
| Use cases | `services.py` | Idempotent import, conflict rules, resolve, folder import. Owns transactions. |
| API | `graphql_api.py`, `rest_api.py` | GraphQL for the dashboard, REST for uploads, CSV export, health and the scheduler. |
| UI | `static/` | One page, plain HTML, CSS and JavaScript, no build step. |

## Data model

| Table | Key columns | Notes |
|---|---|---|
| `transactions` | `reference` (unique), `acquirer`, `business_date`, `amount_minor`, `currency` | Our side of the books |
| `settlement_batches` | `file_sha256` (unique), (`acquirer`, `business_date`) unique | One row per imported file |
| `discrepancies` | `batch_id`, `kind`, `reference`, `expected_minor` and `expected_currency`, `settled_minor` and `settled_currency`, `resolved` | Only the problems are stored; matches are a count |

## Decisions

1. **Integers in minor units, never floats.** JOD has three decimals and JPY none, so the exponent comes from the currency.
2. **The file hash is the idempotency key.** A retry, a double click or a re-run of the nightly job cannot create a second batch. A unique constraint backs it up, so two imports racing each other still end with one batch.
3. **Reject the whole file, never part of it.** A file that fails a control total cannot be trusted line by line.
4. **The matching engine is pure.** It has no database or HTTP, so the business rules are tested fast and exactly.
5. **Errors are split in two.** Business errors (`DomainError`) carry a message that is safe to show, and are logged by message only, never with the request text. Anything else is masked as "Unexpected error." in GraphQL and REST, and logged with its stack trace.
6. **Cross-site POSTs are refused** with the `Sec-Fetch-Site` header that every modern browser sends; scripts and the scheduler send none.
7. **The browser never parses server data as HTML.** The dashboard builds nodes with `textContent`, and a strict Content Security Policy allows only the app's own files.

## Testing seams

| Seam | How |
|---|---|
| Parser and money | Unit tests on strings |
| Engine | Unit tests on plain data |
| API and services | Flask test client against a real database: SQLite locally, PostgreSQL 17 in CI |
| Container | CI starts the Docker stack, seeds, imports the sample file and checks the counts |

## Configuration

All settings come from environment variables: `DATABASE_URL`, `MAX_FILE_BYTES` (default 1,000,000), `JOB_TOKEN` (job endpoint is off when empty), `INBOX_DIR`, `GRAPHQL_IDE`.

## Next steps

Sign-in with roles (analyst, viewer), schema migrations with Alembic, several files per acquirer per day, and an audit log of who resolved what.
