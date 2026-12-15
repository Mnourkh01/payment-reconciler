import io

from helpers import SAMPLES, gql, record, settlement
from reconciler import services

IMPORT = """mutation($fileName: String!, $content: String!) {
  importSettlement(fileName: $fileName, content: $content) {
    alreadyImported
    batch { id acquirer businessDate recordCount matchedCount discrepancyCount openCount counts { kind total open } }
  }
}"""
DISCREPANCIES = """query($batchId: Int!, $kind: DiscrepancyKind, $openOnly: Boolean!) {
  discrepancies(batchId: $batchId, kind: $kind, openOnly: $openOnly) {
    id kind reference expectedAmount settledAmount note resolved resolutionNote
  }
}"""
RESOLVE = """mutation($id: Int!, $note: String!) {
  resolveDiscrepancy(id: $id, note: $note) { id resolved resolutionNote }
}"""
BATCHES = "query { batches { id acquirer businessDate matchedCount discrepancyCount openCount } }"


def mixed_file() -> str:
    return settlement(
        [
            record("TX-0001", "100.00"),
            record("TX-0002", "152.50"),
            record("TX-0003", "40.00"),
            record("TX-0003", "40.00"),
            record("TX-0099", "60.00"),
        ]
    )


def seed_mixed(ledger) -> None:
    ledger(("TX-0001", 10000, "EUR"), ("TX-0002", 12550, "EUR"), ("TX-0003", 4000, "EUR"), ("TX-0004", 2640, "EUR"))


def import_mixed(client, ledger) -> dict:
    seed_mixed(ledger)
    body = gql(client, IMPORT, fileName="northbank.txt", content=mixed_file())
    assert body.get("errors") is None, body
    return body["data"]["importSettlement"]


def test_health_reports_the_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "database": "ok"}


def test_dashboard_is_served_with_a_strict_content_security_policy(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Payment Reconciler" in response.data
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"


def test_import_reconciles_and_counts_every_kind(client, ledger):
    result = import_mixed(client, ledger)
    batch = result["batch"]
    assert result["alreadyImported"] is False
    assert (batch["recordCount"], batch["matchedCount"], batch["discrepancyCount"]) == (5, 2, 4)
    assert {c["kind"]: c["total"] for c in batch["counts"]} == {
        "AMOUNT_MISMATCH": 1,
        "MISSING_IN_SETTLEMENT": 1,
        "UNEXPECTED_IN_SETTLEMENT": 1,
        "DUPLICATE_IN_SETTLEMENT": 1,
    }

    rows = gql(client, DISCREPANCIES, batchId=batch["id"], kind="AMOUNT_MISMATCH", openOnly=False)["data"]
    [mismatch] = rows["discrepancies"]
    assert mismatch["reference"] == "TX-0002"
    assert (mismatch["expectedAmount"], mismatch["settledAmount"]) == ("125.50 EUR", "152.50 EUR")


def test_importing_the_same_file_twice_is_safe(client, ledger):
    first = import_mixed(client, ledger)
    second = gql(client, IMPORT, fileName="retry.txt", content=mixed_file())["data"]["importSettlement"]
    assert second["alreadyImported"] is True
    assert second["batch"]["id"] == first["batch"]["id"]
    assert len(gql(client, BATCHES)["data"]["batches"]) == 1


def test_a_different_file_for_the_same_bank_and_day_is_refused(client, ledger):
    import_mixed(client, ledger)
    other = settlement([record("TX-0001", "100.00")], batch="000999")
    body = gql(client, IMPORT, fileName="other.txt", content=other)
    assert body["data"] is None
    assert "already has a different settlement file" in body["errors"][0]["message"]


def test_an_invalid_file_explains_which_line(client):
    body = gql(client, IMPORT, fileName="bad.txt", content=settlement([record("TX-0001", "10.00")], totals="EUR:99.00"))
    assert "line 3" in body["errors"][0]["message"]


def test_unexpected_errors_are_masked(client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("password=hunter2 at db.internal")

    monkeypatch.setattr(services, "import_settlement", boom)
    body = gql(client, IMPORT, fileName="a.txt", content="x")
    assert body["errors"][0]["message"] == "Unexpected error."

    rest = client.post("/api/settlements", data=b"x", content_type="text/plain")
    assert rest.status_code == 500
    assert rest.get_json() == {"error": "Unexpected error."}


def test_query_mistakes_are_explained_not_masked(client):
    body = client.post("/graphql", json={"query": "query { batchez { id } }"}).get_json()
    assert "batchez" in body["errors"][0]["message"]


def test_a_refused_card_number_never_reaches_the_log(client, caplog):
    caplog.set_level("DEBUG")
    leaked = settlement([record("TX-0001", "10.00", pan="4111111111111111")])
    body = gql(client, IMPORT, fileName="leak.txt", content=leaked)
    assert "unmasked card number" in body["errors"][0]["message"]
    assert "4111111111111111" not in caplog.text
    assert "4111111111111111" not in str(body)


def test_resolving_a_discrepancy(client, ledger):
    batch_id = import_mixed(client, ledger)["batch"]["id"]
    rows = gql(client, DISCREPANCIES, batchId=batch_id, kind="MISSING_IN_SETTLEMENT", openOnly=True)
    target = rows["data"]["discrepancies"][0]

    resolved = gql(client, RESOLVE, id=target["id"], note="Bank confirmed late settlement on 15 Dec")
    assert resolved["data"]["resolveDiscrepancy"]["resolved"] is True

    again = gql(client, RESOLVE, id=target["id"], note="second click")
    assert "already resolved" in again["errors"][0]["message"]
    still_open = gql(client, DISCREPANCIES, batchId=batch_id, kind=None, openOnly=True)["data"]["discrepancies"]
    assert target["id"] not in [d["id"] for d in still_open]


def test_resolve_needs_a_real_note_and_a_real_id(client, ledger):
    batch_id = import_mixed(client, ledger)["batch"]["id"]
    first = gql(client, DISCREPANCIES, batchId=batch_id, kind=None, openOnly=False)["data"]["discrepancies"][0]
    assert "3 to 500" in gql(client, RESOLVE, id=first["id"], note="  ")["errors"][0]["message"]
    assert "does not exist" in gql(client, RESOLVE, id=999_999, note="checked")["errors"][0]["message"]


def test_rest_upload_returns_201_then_200(client, ledger):
    seed_mixed(ledger)
    data = {"file": (io.BytesIO(mixed_file().encode()), "northbank.txt")}
    first = client.post("/api/settlements", data=data, content_type="multipart/form-data")
    assert first.status_code == 201
    assert first.get_json()["batch"]["matchedCount"] == 2

    second = client.post("/api/settlements?name=northbank.txt", data=mixed_file(), content_type="text/plain")
    assert second.status_code == 200
    assert second.get_json()["alreadyImported"] is True


def test_rest_upload_accepts_curl_default_content_type_and_a_byte_order_mark(client):
    # curl --data-binary @file sends application/x-www-form-urlencoded unless told otherwise.
    plain = client.post(
        "/api/settlements?name=a.txt",
        data=settlement([record("TX-0001", "1.00")]),
        content_type="application/x-www-form-urlencoded",
    )
    assert plain.status_code == 201
    bom = "\ufeff" + settlement([record("TX-0001", "1.00")], day="2026-12-15")
    assert client.post("/api/settlements", data=bom.encode(), content_type="text/plain").status_code == 201


def test_cross_site_posts_are_refused(client):
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert client.post("/api/settlements", data=b"x", content_type="text/plain", headers=headers).status_code == 403
    assert client.post("/graphql", json={"query": BATCHES}, headers=headers).status_code == 403
    same = client.post("/graphql", json={"query": BATCHES}, headers={"Sec-Fetch-Site": "same-origin"})
    assert same.status_code == 200


def test_currency_mismatch_shows_each_side_in_its_own_currency(client, ledger):
    ledger(("TX-0001", 10000, "JOD"))
    batch_id = gql(client, IMPORT, fileName="fx.txt", content=settlement([record("TX-0001", "10.00", "USD")]))["data"][
        "importSettlement"
    ]["batch"]["id"]
    [row] = gql(client, DISCREPANCIES, batchId=batch_id, kind=None, openOnly=False)["data"]["discrepancies"]
    assert (row["expectedAmount"], row["settledAmount"]) == ("10.000 JOD", "10.00 USD")
    csv_body = client.get(f"/api/batches/{batch_id}/discrepancies.csv").get_data(as_text=True)
    assert "10.000 JOD,10.00 USD" in csv_body


def test_rest_upload_errors_are_json_with_status_codes(client):
    bad = client.post(
        "/api/settlements", data=settlement([record("TX-0001", "1.00")], count=5), content_type="text/plain"
    )
    assert bad.status_code == 422
    assert bad.get_json()["line"] == 3

    too_big = client.post("/api/settlements", data=b"x" * 20_001, content_type="text/plain")
    assert too_big.status_code == 413

    empty = client.post("/api/settlements", data=b"", content_type="text/plain")
    assert empty.status_code == 422


def test_csv_export_defuses_spreadsheet_formulas(client, ledger):
    batch_id = import_mixed(client, ledger)["batch"]["id"]
    first = gql(client, DISCREPANCIES, batchId=batch_id, kind=None, openOnly=False)["data"]["discrepancies"][0]
    gql(client, RESOLVE, id=first["id"], note='=HYPERLINK("http://evil.example","click")')

    response = client.get(f"/api/batches/{batch_id}/discrepancies.csv")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    body = response.get_data(as_text=True)
    assert "'=HYPERLINK" in body
    assert ",=HYPERLINK" not in body
    assert client.get("/api/batches/999/discrepancies.csv").status_code == 404


def test_job_endpoint_needs_the_token(client):
    assert client.post("/api/jobs/import-inbox").status_code == 401
    wrong = client.post("/api/jobs/import-inbox", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401


def test_job_endpoint_is_off_without_a_token(app, client):
    app.config["JOB_TOKEN"] = None
    assert client.post("/api/jobs/import-inbox", headers={"Authorization": "Bearer x"}).status_code == 404


def test_job_imports_the_inbox_and_is_safe_to_rerun(app, client, ledger):
    seed_mixed(ledger)
    inbox = app.config["INBOX_DIR"]
    with open(f"{inbox}/good.txt", "w", encoding="utf-8") as handle:
        handle.write(mixed_file())
    with open(f"{inbox}/bad.txt", "w", encoding="utf-8") as handle:
        handle.write("not a settlement file")
    headers = {"Authorization": "Bearer test-job-token"}

    first = client.post("/api/jobs/import-inbox", headers=headers).get_json()["files"]
    assert {f["file"]: f["status"] for f in first} == {"bad.txt": "rejected", "good.txt": "imported"}

    second = client.post("/api/jobs/import-inbox", headers=headers).get_json()["files"]
    assert {f["file"]: f["status"] for f in second} == {"bad.txt": "rejected", "good.txt": "already imported"}


def test_job_skips_an_oversized_file_without_reading_it(app, client):
    with open(f"{app.config['INBOX_DIR']}/huge.txt", "wb") as handle:
        handle.write(b"x" * 20_001)
    [report] = client.post("/api/jobs/import-inbox", headers={"Authorization": "Bearer test-job-token"}).get_json()[
        "files"
    ]
    assert report["status"] == "rejected"
    assert "larger than" in report["reason"]


def test_cli_seeds_the_demo_and_imports_the_sample_files(app):
    runner = app.test_cli_runner()
    assert "added 17 transactions" in runner.invoke(args=["seed-demo", str(SAMPLES / "transactions.csv")]).output
    assert "added 0 transactions" in runner.invoke(args=["seed-demo", str(SAMPLES / "transactions.csv")]).output

    output = runner.invoke(args=["import-folder", str(SAMPLES)]).output
    assert output.count('"status": "imported"') == 2

    with app.test_client() as client:
        batches = {b["businessDate"]: b for b in gql(client, BATCHES)["data"]["batches"]}
    assert (batches["2026-12-14"]["matchedCount"], batches["2026-12-14"]["discrepancyCount"]) == (10, 4)
    assert (batches["2026-12-15"]["matchedCount"], batches["2026-12-15"]["discrepancyCount"]) == (5, 0)
