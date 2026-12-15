# Process definition: daily card settlement reconciliation

## Purpose

Every night the acquiring bank pays out the card payments it settled for the previous business day and sends a settlement file that lists them. Reconciliation proves that every payment we captured was paid, at the right amount, exactly once, and that the bank paid nothing we do not know about.

## Actors

| Actor | Role |
|---|---|
| Acquiring bank | Sends one settlement file per business day |
| Scheduler (Kestra or cron) | Starts the import every night |
| Payment Reconciler (this service) | Validates the file, matches it, records discrepancies |
| Payment operations analyst | Reviews discrepancies, follows up, resolves each one with a note |

## Typical manual process (as-is)

1. The analyst downloads the bank file and opens it in a spreadsheet.
2. Exports the day's captured payments from the payment system.
3. Matches the two with lookups, by hand, and highlights differences.
4. Emails finance a list of problems.

Problems: slow, easy to miss a row, no audit trail of what was decided, and card data ends up in spreadsheets.

## Automated process (to-be)

1. The bank drops `settlement-<ACQUIRER>-<DATE>.txt` in the inbox.
2. At 02:30 the scheduler calls the import job (`POST /api/jobs/import-inbox`, token protected).
3. The service validates each file (structure, control totals, masked card numbers, currency decimals). A bad file is rejected whole, with the line number, and nothing is stored.
4. The service matches every record against our captured payments for that acquirer and day.
5. Matches are counted. Each problem becomes a discrepancy with one of four kinds.
6. The analyst opens the dashboard, works the open discrepancies, and resolves each with a note. The list can be exported to CSV for finance.

## Business rules

| ID | Rule |
|---|---|
| BR1 | A file has one `HDR` header, zero or more `TXN` records and one `TRL` trailer. The trailer's record count and its amount total for each currency must equal the records. |
| BR2 | Card numbers must arrive masked (first 6 and last 4 digits). Any run of 13 or more digits rejects the whole file, and no single field is wide enough to hold a card number: a reference, acquirer or file name has at most 12 digits (our own references follow the same limit, so the `TX-YYYYMMDD-NNNN` format allows 9,999 payments a day), so 4111-1111-1111-1111 in any field makes the record invalid. Error messages never repeat a value from the file. Either way the whole file is rejected, and the number is never stored or repeated in an error. |
| BR3 | Amounts are stored as integers in minor units. A record with more decimals than its currency allows (JOD 3, EUR 2, JPY 0), or more than 9 digits before the point, is invalid. |
| BR4 | One settlement file per acquirer per business day. Importing the same file again does nothing and reports "already imported". A different file for the same acquirer and day is refused. |
| BR5 | Records match our payments by reference, then amount and currency must be equal. |
| BR6 | Discrepancy kinds: **Amount mismatch** (amount or currency differs), **Not paid by bank** (captured by us, missing from the file), **Not in our records** (in the file, unknown to us), **Paid twice** (the same reference appears again in the file). |
| BR7 | Resolving needs a note of 3 to 500 characters. A resolved discrepancy cannot be resolved again. |
| BR8 | CSV exports defuse cells that a spreadsheet would run as a formula. |

## Exceptions

| Situation | System behaviour | Who acts |
|---|---|---|
| File is cut off or edited (control totals wrong) | Rejected, line of the trailer reported | Analyst asks the bank to resend |
| Unmasked card number | Rejected, line reported, number not echoed | Analyst raises a security incident with the bank |
| Same file delivered twice | Second import is a no-op | Nobody |
| Corrected file for a day already imported | Refused as a conflict | Analyst handles the correction outside this version |
| Database down during the nightly job | Job fails, health check reports `503`, nothing half-written | Operations re-runs the job; it is safe to repeat |

## Out of scope for version 1

Sign-in and roles, chargebacks and refunds, partial captures, several files per acquirer per day, and currency conversion.
