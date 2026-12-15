from datetime import date

import pytest

from helpers import record, settlement
from reconciler.parser import SettlementFileError, parse_settlement


def test_parses_a_valid_file():
    parsed = parse_settlement(
        settlement([record("TX-0001", "125.50"), record("TX-0002", "18.500", "JOD", pan="512345******4821")])
    )
    assert parsed.acquirer == "NORTHBANK"
    assert parsed.business_date == date(2026, 12, 14)
    assert parsed.batch_number == "000123"
    assert [r.reference for r in parsed.records] == ["TX-0001", "TX-0002"]
    assert parsed.records[0].amount_minor == 12550
    assert parsed.records[1].amount_minor == 18500
    assert parsed.records[1].card_last4 == "4821"
    assert parsed.records[1].line_number == 3


def test_accepts_windows_line_endings_and_blank_lines():
    text = settlement([record("TX-0001", "10.00")]).replace("\n", "\r\n") + "\r\n\r\n"
    assert len(parse_settlement(text).records) == 1


def test_a_file_with_only_header_and_trailer_is_valid():
    assert parse_settlement(settlement([])).records == []


@pytest.mark.parametrize("text", ["", "   \n\n"])
def test_rejects_an_empty_file(text):
    with pytest.raises(SettlementFileError, match="empty"):
        parse_settlement(text)


def test_rejects_a_missing_header():
    text = settlement([record("TX-0001", "10.00")]).split("\n", 1)[1]
    with pytest.raises(SettlementFileError) as error:
        parse_settlement(text)
    assert error.value.line == 1


def test_rejects_a_file_without_trailer():
    with pytest.raises(SettlementFileError, match="TRL"):
        parse_settlement("HDR|ACQ=NORTHBANK|DATE=2026-12-14|BATCH=000123\n")


def test_rejects_an_impossible_date():
    with pytest.raises(SettlementFileError, match="real date"):
        parse_settlement(settlement([], day="2026-02-30"))


def test_points_to_the_bad_line_without_repeating_it():
    text = settlement([record("TX-0001", "10.00"), "TXN|REF=TX-0002|garbage", record("TX-0003", "5.00")], count=3)
    with pytest.raises(SettlementFileError) as error:
        parse_settlement(text)
    assert error.value.line == 3
    assert "garbage" not in str(error.value)


def test_rejects_more_decimals_than_the_currency_has():
    with pytest.raises(SettlementFileError, match="line 2"):
        parse_settlement(settlement([record("TX-0001", "10.5", "JPY")]))


def test_trailer_count_must_match():
    with pytest.raises(SettlementFileError, match="2 records but the file has 1"):
        parse_settlement(settlement([record("TX-0001", "10.00")], count=2))


def test_trailer_totals_must_match():
    with pytest.raises(SettlementFileError, match="trailer totals"):
        parse_settlement(settlement([record("TX-0001", "10.00")], totals="EUR:100.00"))


def test_trailer_totals_are_per_currency_so_currencies_cannot_cancel_out():
    # 1.000 JOD and 1.00 EUR add up to the same number, but they are not the same money.
    records = [record("TX-0001", "1.000", "JOD")]
    with pytest.raises(SettlementFileError, match="trailer totals"):
        parse_settlement(settlement(records, totals="EUR:1.00"))
    assert parse_settlement(settlement(records, totals="JOD:1.000")).records[0].amount_minor == 1000


def test_trailer_cannot_list_a_currency_twice():
    with pytest.raises(SettlementFileError, match="twice"):
        parse_settlement(settlement([record("TX-0001", "1.00")], totals="EUR:1.00;EUR:0.00"))


def test_refuses_an_unmasked_card_number_and_never_echoes_it():
    text = settlement([record("TX-0001", "10.00", pan="4111111111111111")])
    with pytest.raises(SettlementFileError) as error:
        parse_settlement(text)
    assert "unmasked card number" in str(error.value)
    assert "4111111111111111" not in str(error.value)
    assert error.value.line == 2


@pytest.mark.parametrize("hidden", ["4111-1111-1111-1111", "4111 1111 1111 1111"])
def test_refuses_a_card_number_split_by_dashes_or_spaces(hidden):
    text = settlement([record("TX-0001", "10.00")]).replace("AUTH=A1B2C3", f"AUTH=A1B2C3|{hidden}")
    with pytest.raises(SettlementFileError, match="line 2: is not a valid TXN record"):
        parse_settlement(text)
