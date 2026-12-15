import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from werkzeug.exceptions import InternalServerError

from helpers import gql, record, settlement
from reconciler import graphql_api
from reconciler.parser import SettlementFileError, parse_settlement
from reconciler.rest_api import http_error

CARD = "4111111111111111"
LEAKY_FILE = settlement([record("TX-0001", "10.00", pan=CARD)])
DISCREPANCIES = "query($batchId: Int!) { discrepancies(batchId: $batchId) { id } }"


def test_references_with_up_to_12_digits_import():
    references = [f"TX-20261214-{n:04d}" for n in range(1, 201)]
    parsed = parse_settlement(settlement([record(ref, "1.00") for ref in references]))
    assert len(parsed.records) == 200


@pytest.mark.parametrize(
    "hidden",
    ["3782 822463 10005", "|4111-1111-1111-1111|"],
)
def test_card_numbers_written_in_groups_make_the_file_invalid(hidden):
    text = settlement([record("TX-0001", "10.00")]).replace("AUTH=A1B2C3", f"AUTH=A1B2C3|{hidden}")
    with pytest.raises(SettlementFileError, match="line 2"):
        parse_settlement(text)


def test_any_long_run_of_digits_is_refused_as_a_card_number():
    text = settlement([], acquirer="BANK41111111111111110000")
    with pytest.raises(SettlementFileError, match="unmasked card number"):
        parse_settlement(text)


def test_an_amount_cannot_be_wide_enough_to_hold_a_card_number():
    with pytest.raises(SettlementFileError, match="not a valid TXN record"):
        parse_settlement(settlement([record("TX-0001", "411111111111.111", "JOD")]))


@pytest.mark.parametrize(
    "payload",
    [
        {
            "query": 'mutation { importSettlement(fileName: "a.txt", content: '
            + repr(LEAKY_FILE).replace("'", '"')
            + ") { alreadyImported } }"
        },
        {
            "query": 'mutation($c: String!) { importSettlement(fileName: "a.txt", content: $c) { alreadyImported } }',
            "variables": {"c": LEAKY_FILE},
        },
        {
            "query": 'mutation($c: String!) { importSettlement(fileName: "a.txt", content: $c) { alreadyImported } }',
            "variables": {"c": LEAKY_FILE.splitlines()},
        },
    ],
    ids=["inline in the query text", "as a variable", "as a list instead of a string"],
)
def test_a_card_number_never_reaches_the_log_however_it_is_sent(client, caplog, payload):
    caplog.set_level("DEBUG")
    body = client.post("/graphql", json=payload).get_json()
    assert body["errors"]
    assert CARD not in caplog.text


def test_a_wrong_variable_type_is_explained_not_masked(client):
    body = client.post("/graphql", json={"query": DISCREPANCIES, "variables": {"batchId": "abc"}}).get_json()
    message = body["errors"][0]["message"]
    assert message != "Unexpected error."
    assert "batchId" in message


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_posts_from_other_sites_are_refused(client, site):
    response = client.post("/graphql", json={"query": "{ batches { id } }"}, headers={"Sec-Fetch-Site": site})
    assert response.status_code == 403


def test_http_errors_are_json_too(client):
    too_big = client.post("/api/settlements", data=b"x" * 100_000, content_type="text/plain")
    assert too_big.status_code == 413
    assert "error" in too_big.get_json()

    missing = client.get("/no-such-page")
    assert missing.status_code == 404
    assert "error" in missing.get_json()


def test_resolve_input_is_validated_through_the_api(client):
    body = gql(client, 'mutation { resolveDiscrepancy(id: 1, note: "ok") { id } }')
    assert "3 to 500" in body["errors"][0]["message"]


@pytest.mark.parametrize(
    "reference",
    [
        "3056-930902-5904",
        "4111-1111-11111111",
        "4111--1111--1111--1111",
        "4222-2222-2222-2",
        "6011-1111-1111-1111-110",
        "TX-20261214-4111-1111-1111-1111",
        "4111-1111-1111-1111-0001",
        "TX-1-4111-1111-1111-1111",
        "TX-20261214-00001",
    ],
)
def test_a_reference_cannot_hold_13_or_more_digits(reference):
    with pytest.raises(SettlementFileError, match="more than 12 digits"):
        parse_settlement(settlement([record(reference, "10.00")]))


@pytest.mark.parametrize("mode", ["multipart", "raw body"])
def test_rest_uploads_never_log_the_card_number(client, caplog, mode):
    caplog.set_level("DEBUG")
    if mode == "multipart":
        data = {"file": (io.BytesIO(LEAKY_FILE.encode()), "leak.txt")}
        response = client.post("/api/settlements", data=data, content_type="multipart/form-data")
    else:
        response = client.post("/api/settlements", data=LEAKY_FILE, content_type="text/plain")
    assert response.status_code == 422
    assert CARD not in caplog.text
    assert CARD not in response.get_data(as_text=True)


def test_the_nightly_job_never_logs_the_card_number(app, client, caplog):
    caplog.set_level("DEBUG")
    with open(f"{app.config['INBOX_DIR']}/leak.txt", "w", encoding="utf-8") as handle:
        handle.write(LEAKY_FILE)
    response = client.post("/api/jobs/import-inbox", headers={"Authorization": "Bearer test-job-token"})
    assert response.get_json()["files"][0]["status"] == "rejected"
    assert CARD not in caplog.text
    assert CARD not in response.get_data(as_text=True)


def test_graphql_request_errors_are_json(client):
    bad_json = client.post("/graphql", data="{not json", content_type="application/json")
    assert bad_json.status_code == 400
    assert "error" in bad_json.get_json()
    no_query = client.post("/graphql", json={})
    assert no_query.status_code == 400
    assert "error" in no_query.get_json()


def test_method_not_allowed_keeps_the_allow_header(client):
    response = client.delete("/api/settlements")
    assert response.status_code == 405
    assert "POST" in response.headers["Allow"]
    assert "error" in response.get_json()


def test_the_inbox_skips_folders_and_reports_unreadable_files(app, client, monkeypatch):
    inbox = Path(app.config["INBOX_DIR"])
    (inbox / "a-folder.txt").mkdir()
    (inbox / "locked.txt").write_text("anything", encoding="utf-8")
    real_open = Path.open

    def locked_open(self, *args, **kwargs):
        if self.name == "locked.txt":
            raise PermissionError(13, "Permission denied")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked_open)
    report = client.post("/api/jobs/import-inbox", headers={"Authorization": "Bearer test-job-token"}).get_json()
    assert [f["file"] for f in report["files"]] == ["locked.txt"]
    assert report["files"][0]["reason"] == "cannot read the file (Permission denied)"


def test_a_null_argument_is_explained_not_masked(client, caplog):
    caplog.set_level("DEBUG")
    query = 'mutation($id: Int = 1) { resolveDiscrepancy(id: $id, note: "abc") { id } }'
    body = client.post("/graphql", json={"query": query, "variables": {"id": None}}).get_json()
    assert body["errors"][0]["message"] != "Unexpected error."
    assert "GraphQL resolver failed" not in caplog.text


def test_a_broken_answer_is_masked_and_logged_as_a_bug(client, caplog, monkeypatch):
    caplog.set_level("DEBUG")
    row = SimpleNamespace(
        id=2**40,
        kind="AMOUNT_MISMATCH",
        reference="TX-0001",
        expected_minor=None,
        expected_currency=None,
        settled_minor=None,
        settled_currency=None,
        note="n",
        resolved=True,
        resolution_note="r",
        resolved_at=None,
    )
    monkeypatch.setattr(graphql_api.services, "resolve_discrepancy", lambda *_args: row)
    body = gql(client, 'mutation { resolveDiscrepancy(id: 1, note: "checked") { id } }')
    assert body["errors"][0]["message"] == "Unexpected error."
    assert "GraphQL resolver failed" in caplog.text


def test_a_500_never_shows_internal_details(app):
    with app.test_request_context():
        response = http_error(InternalServerError("database password is hunter2"))
    assert response.status_code == 500
    assert response.get_json() == {"error": "Unexpected error."}


AMEX = "378282246310005"


def test_a_card_number_in_the_trailer_totals_is_never_repeated(client, caplog):
    caplog.set_level("DEBUG")
    text = settlement([record("TX-0001", "10.00")], totals="EUR:378282246310.005")
    response = client.post("/api/settlements", data=text, content_type="text/plain")
    assert response.status_code == 422
    body = gql(
        client, 'mutation($c: String!) { importSettlement(fileName: "a.txt", content: $c) { alreadyImported } }', c=text
    )
    assert body["errors"]
    for seen in (response.get_data(as_text=True), str(body), caplog.text):
        assert "378282246310" not in seen


@pytest.mark.parametrize("acquirer", ["411111111111X1111", "4111X1111X1111X1111"])
def test_an_acquirer_cannot_hold_a_card_number_split_by_letters(acquirer):
    with pytest.raises(SettlementFileError, match="acquirer has more than 12 digits"):
        parse_settlement(settlement([record("TX-0001", "10.00")], acquirer=acquirer))


def test_non_ascii_digits_make_the_record_invalid():
    text = settlement([record("TX-0001", "10.00")]).replace(
        "411111******1111", "\u0664\u0661\u0661\u0661\u0661\u0661******\u0661\u0661\u0661\u0661"
    )
    with pytest.raises(SettlementFileError, match="line 2: is not a valid TXN record"):
        parse_settlement(text)


def test_a_file_name_holding_a_card_number_is_refused_and_not_stored(client):
    text = settlement([record("TX-0001", "10.00")])
    data = {"file": (io.BytesIO(text.encode()), "card-4111111111111111.txt")}
    response = client.post("/api/settlements", data=data, content_type="multipart/form-data")
    assert response.status_code == 422
    assert "4111111111111111" not in response.get_data(as_text=True)
    assert gql(client, "{ batches { id } }")["data"]["batches"] == []


def test_our_own_references_follow_the_same_digit_limit(app, tmp_path):
    csv_file = tmp_path / "ours.csv"
    csv_file.write_text(
        "reference,acquirer,business_date,merchant,amount,currency,card_last4\n"
        "TX-20261214-4111111111111111,NORTHBANK,2026-12-14,Shop,10.00,EUR,1111\n",
        encoding="utf-8",
    )
    result = app.test_cli_runner().invoke(args=["seed-demo", str(csv_file)])
    assert result.exit_code != 0
    assert "more than 12 digits" in result.output
