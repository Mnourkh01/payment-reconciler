import pytest

from helpers import gql, record, settlement
from reconciler.parser import SettlementFileError, parse_settlement

CARD = "4111111111111111"
LEAKY_FILE = settlement([record("TX-0001", "10.00", pan=CARD)])
DISCREPANCIES = "query($batchId: Int!) { discrepancies(batchId: $batchId) { id } }"


def test_a_long_dashed_reference_is_not_mistaken_for_a_card_number():
    parsed = parse_settlement(settlement([record("TX-20261214-00001", "10.00")]))
    assert parsed.records[0].reference == "TX-20261214-00001"


@pytest.mark.parametrize("hidden", ["4111-1111-1111-1111", "4111 1111 1111 1111", "3782 822463 10005"])
def test_card_numbers_written_in_groups_are_refused(hidden):
    text = settlement([record("TX-0001", "10.00")]).replace("AUTH=A1B2C3", f"AUTH=A1B2C3|{hidden}")
    with pytest.raises(SettlementFileError, match="unmasked card number"):
        parse_settlement(text)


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
