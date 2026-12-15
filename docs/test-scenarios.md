# Test scenarios (pre-UAT)

Run against the Docker stack with the demo data: `docker compose up --build`, then `docker compose exec app flask seed-demo`. Every scenario is also covered by an automated test, named in the last column.

| ID | Scenario | Steps | Expected result | Automated by |
|---|---|---|---|---|
| TS-01 | Happy day | Import `samples/settlement-NORTHBANK-2026-12-15.txt` | Batch shows 5 of 5 matched, "All clear", no discrepancies | `test_cli_seeds_the_demo_and_imports_the_sample_files` (checks 5 matched, 0 discrepancies) |
| TS-02 | A day with problems | Import `samples/settlement-NORTHBANK-2026-12-14.txt` | 10 matched; 1 amount mismatch, 1 not paid by bank, 1 not in our records, 1 paid twice | `test_cli_seeds_the_demo_and_imports_the_sample_files` (checks 10 and 4), CI Docker smoke test |
| TS-03 | Amount mismatch shows both sides | Open the 14 Dec batch, filter "Amount mismatch" | `TX-20261214-0005`: we recorded 125.50 EUR, bank settled 152.50 EUR | `test_import_reconciles_and_counts_every_kind` (same values through the API) |
| TS-04 | Same file twice | Import the 14 Dec file again | Message "already imported"; still one batch | `test_importing_the_same_file_twice_is_safe` |
| TS-05 | Corrected file for the same day | Import a different file for NORTHBANK, 14 Dec | Refused as a conflict, nothing stored | `test_a_different_file_for_the_same_bank_and_day_is_refused` |
| TS-06 | Unmasked card number | Import `samples/invalid/unmasked-card-number.txt` | Refused, "line 2: contains an unmasked card number", the number is not shown | `test_refuses_an_unmasked_card_number_and_never_echoes_it`, `test_a_reference_cannot_hold_13_or_more_digits`, `test_card_numbers_written_in_groups_make_the_file_invalid`, CI Docker smoke test |
| TS-07 | Wrong control total | Import `samples/invalid/wrong-control-total.txt` | Refused, points to the trailer line | `test_trailer_totals_must_match`, `test_trailer_totals_are_per_currency_so_currencies_cannot_cancel_out` |
| TS-08 | Too many decimals | Record with `AMT=10.5` and `CUR=JPY` | Refused with the line number | `test_rejects_more_decimals_than_the_currency_has` |
| TS-09 | File too large | Upload more than `MAX_FILE_BYTES` | `413`, nothing stored | `test_rest_upload_errors_are_json_with_status_codes` |
| TS-10 | Resolve a discrepancy | Click Resolve, write a note, Save | Row shows Resolved with the note; open count drops by one | `test_resolving_a_discrepancy` |
| TS-11 | Resolve twice or without a note | Resolve the same item again, or save a blank note | Clear error, nothing changes | `test_resolving_a_discrepancy` (second resolve), `test_resolve_needs_a_real_note_and_a_real_id` |
| TS-12 | CSV export is spreadsheet safe | Resolve with a note starting with `=`, export CSV | The cell starts with `'`, so the spreadsheet shows text | `test_csv_export_defuses_spreadsheet_formulas` |
| TS-13 | Nightly job | Put files in `inbox/`, call the job with the token, then call it again | First run imports, second run reports "already imported"; bad files are listed as rejected | `test_job_imports_the_inbox_and_is_safe_to_rerun` |
| TS-14 | Job security | Call the job with no token or a wrong token | `401`; with `JOB_TOKEN` unset the endpoint answers `404` | `test_job_endpoint_needs_the_token`, `test_job_endpoint_is_off_without_a_token` |
| TS-15 | Internal errors stay internal | Force an unexpected server error | The client sees "Unexpected error.", details stay in the log | `test_unexpected_errors_are_masked` |
| TS-16 | Different currency | We recorded 10.000 JOD, the bank settled 10.00 USD | Amount mismatch showing "10.000 JOD" and "10.00 USD", also in the CSV | `test_currency_mismatch_shows_each_side_in_its_own_currency` |
| TS-17 | Forged upload from another website | POST from another site while the analyst is signed in | `403`, nothing stored | `test_cross_site_posts_are_refused`, `test_posts_from_other_sites_are_refused` |
| TS-18 | Card number never logged | Import a file with a full card number | Refused; the number is not in the server log or the answer | `test_a_refused_card_number_never_reaches_the_log`, `test_a_card_number_never_reaches_the_log_however_it_is_sent`, `test_rest_uploads_never_log_the_card_number`, `test_the_nightly_job_never_logs_the_card_number` |
| TS-19 | References and card numbers | Import references such as `TX-20261214-0001`, then one with 13 or more digits such as `TX-20261214-4111-1111-1111-1111` | The first imports; the second is refused with "the reference has more than 12 digits" | `test_references_with_up_to_12_digits_import`, `test_a_reference_cannot_hold_13_or_more_digits` |
