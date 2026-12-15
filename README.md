# Payment Reconciler

[![CI](https://github.com/Mnourkh01/payment-reconciler/actions/workflows/ci.yml/badge.svg)](https://github.com/Mnourkh01/payment-reconciler/actions/workflows/ci.yml)

Checks an acquiring bank's daily card settlement file against the payments we recorded, and lists every payment that was paid wrong, not paid, paid twice or paid without our knowledge.

**Python, Flask, GraphQL (Strawberry), PostgreSQL, SQLAlchemy, Docker, pytest, GitHub Actions.** Plain HTML, CSS and JavaScript dashboard, no build step.

![Dashboard showing a settlement batch with 10 matched records and 4 discrepancies](docs/screenshot.png)

## What it does

- **Validates the bank file before trusting it**: regular expressions per record type, control totals in the trailer, correct decimals per currency, and it refuses any file that contains an unmasked card number.
- **Matches every record** against our captured payments for that bank and day, in integer minor units, and stores each problem as a discrepancy: amount mismatch, not paid by bank, not in our records, paid twice.
- **Lets an analyst work the list**: filter, resolve each item with a note, export to CSV for finance.
- **Runs on its own every night**: a token-protected job endpoint imports whatever the bank dropped in the inbox, and is safe to run again.

## Run it

With Docker (PostgreSQL included):

```bash
docker compose up --build
docker compose exec app flask seed-demo          # our side of the books: 17 payments
curl -F "file=@samples/settlement-NORTHBANK-2026-12-14.txt" http://localhost:8000/api/settlements
```

Open http://localhost:8000 for the dashboard and http://localhost:8000/graphql for the GraphQL IDE.

Without Docker (SQLite, Windows or Linux):

```bash
python -m venv .venv
.venv/Scripts/activate            # Linux and macOS: source .venv/bin/activate
pip install -e ".[dev]"
flask --app reconciler init-db
flask --app reconciler seed-demo
flask --app reconciler import-folder samples
flask --app reconciler run --port 8000
```

## The settlement file

```text
HDR|ACQ=NORTHBANK|DATE=2026-12-14|BATCH=000123
TXN|REF=TX-20261214-0001|PAN=512345******4821|AMT=18.500|CUR=JOD|AUTH=A7K2Q9
TXN|REF=TX-20261214-0005|PAN=530000******4242|AMT=152.50|CUR=EUR|AUTH=E5N1P8
TRL|COUNT=2|TOTALS=EUR:152.50;JOD:18.500
```

One header, the settled transactions, and a trailer with the record count and one amount total per currency, so 1.000 JOD can never pass for 1.00 EUR. The full rules (one file per bank per day, what each discrepancy means, what happens on errors) are in the [process definition](docs/process-definition.md).

## API

GraphQL at `/graphql` (send the file content as a variable, never inline in the query text):

```graphql
mutation Import($fileName: String!, $content: String!) {
  importSettlement(fileName: $fileName, content: $content) {
    alreadyImported
    batch { id matchedCount discrepancyCount openCount }
  }
}

query {
  discrepancies(batchId: 1, openOnly: true) {
    id kind reference expectedAmount settledAmount note
  }
}

mutation {
  resolveDiscrepancy(id: 3, note: "Bank confirmed a late settlement on 15 Dec") { id resolved }
}
```

REST:

| Method and path | Purpose | Answers |
|---|---|---|
| `GET /health` | Liveness and database check | `200`, or `503` when the database is down |
| `POST /api/settlements` | Upload a file (multipart `file`, or the raw body with `?name=`, for example `curl --data-binary @file`) | `201` imported, `200` already imported, `409` other file for that day, `413` too large, `422` invalid with `line` |
| `GET /api/batches/{id}/discrepancies.csv` | Export for finance, safe to open in a spreadsheet | `200`, `404` |
| `POST /api/jobs/import-inbox` | Nightly job, needs `Authorization: Bearer <JOB_TOKEN>` | `200` with a per-file report, `401`, `404` when disabled |

A [Postman collection](postman/payment-reconciler.postman_collection.json) covers every call above, each with tests. Run it top to bottom against a fresh database.

Errors are JSON everywhere: `{"error": "...", "line": 3}` for a bad file, and `{"error": "Unexpected error."}` with status `500` for anything unplanned.

## Automation

- `flask import-folder <path>` is the standalone process: it imports every file in a folder and skips the ones already imported.
- `POST /api/jobs/import-inbox` does the same over HTTP for a scheduler.
- [`orchestration/kestra/nightly-reconcile.yml`](orchestration/kestra/nightly-reconcile.yml) is a Kestra flow that calls it at 02:30 every night.

## Quality

- **96 automated tests** (pytest): parser, money and matching rules as fast unit tests, and the API end to end through the Flask test client. CI runs them against **PostgreSQL 17**.
- **CI on every push**: `ruff` lint and format, the tests, then a Docker smoke test that starts the real stack, imports the sample file, checks the counts, and checks that a file with a card number is refused.
- **[Test scenarios](docs/test-scenarios.md)** for manual pre-UAT runs, each linked to the automated test that covers it.

## Security

- Card numbers must arrive masked. Two structural rules keep a full number out: 13 or more digits in a row refuse the file, and no single field is wide enough to hold one (a reference, acquirer or file name has at most 12 digits, an amount at most 9 before the point), so a number split by dashes, spaces or letters makes the record invalid. Error messages never repeat a value from the file. The file is refused whole, and the number is never stored, logged or repeated in an error. Tests check the log for GraphQL (inline, variable, list), REST (multipart, raw body) and the nightly job; the `import-folder` command shares the job's code.
- Error messages name the line, never its content.
- Unexpected server errors reach the client as "Unexpected error." only, in GraphQL and REST. Query mistakes keep their real message.
- SHA-256 of the file is the idempotency key, backed by unique constraints, so retries and races cannot double count.
- The dashboard builds the page with `textContent` only and runs under a strict Content Security Policy.
- CSV exports defuse cells that a spreadsheet would run as a formula.
- The job endpoint compares tokens in constant time and is off unless `JOB_TOKEN` is set.
- Cross-site browser POSTs are refused using the `Sec-Fetch-Site` header, so another website cannot upload a fake file through a signed-in analyst.
- Docker Compose publishes the app on `127.0.0.1` only.
- No sign-in in this version: run it behind your company SSO. See [design notes](docs/design.md).

## Project layout

```text
src/reconciler/
  parser.py        settlement file rules (regex, control totals, masked cards)
  money.py         decimal strings to integer minor units per currency
  engine.py        pure matching logic
  services.py      import, resolve, folder import
  graphql_api.py   GraphQL schema (Strawberry)
  rest_api.py      health, upload, CSV export, nightly job
  cli.py           init-db, seed-demo, import-folder
  static/          dashboard
tests/             96 tests
docs/              process definition, design notes, test scenarios
samples/           demo payments and settlement files, including invalid ones
```

## License

MIT
