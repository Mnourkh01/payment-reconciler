from reconciler.engine import Kind, LedgerEntry, reconcile
from reconciler.parser import SettlementRecord


def rec(line: int, ref: str, amount: int, currency: str = "EUR") -> SettlementRecord:
    return SettlementRecord(line, ref, "411111******1111", amount, currency, "A1B2C3")


def test_everything_matches():
    result = reconcile(
        [LedgerEntry("A", 1000, "EUR"), LedgerEntry("B", 250, "EUR")], [rec(2, "A", 1000), rec(3, "B", 250)]
    )
    assert result.matched == 2
    assert result.findings == []


def test_amount_mismatch_shows_both_sides():
    result = reconcile([LedgerEntry("A", 12550, "EUR")], [rec(2, "A", 15250)])
    [finding] = result.findings
    assert finding.kind is Kind.AMOUNT_MISMATCH
    assert (finding.expected_minor, finding.settled_minor) == (12550, 15250)
    assert "125.50 EUR" in finding.note and "152.50 EUR" in finding.note


def test_currency_mismatch_is_a_mismatch_even_with_the_same_number():
    result = reconcile([LedgerEntry("A", 1000, "EUR")], [rec(2, "A", 1000, "USD")])
    [finding] = result.findings
    assert finding.kind is Kind.AMOUNT_MISMATCH
    assert (finding.expected_currency, finding.settled_currency) == ("EUR", "USD")
    assert "10.00 EUR" in finding.note and "10.00 USD" in finding.note
    assert result.matched == 0


def test_captured_but_not_settled_is_missing():
    result = reconcile([LedgerEntry("A", 1000, "EUR"), LedgerEntry("B", 500, "EUR")], [rec(2, "A", 1000)])
    [finding] = result.findings
    assert finding.kind is Kind.MISSING_IN_SETTLEMENT
    assert finding.reference == "B"
    assert finding.settled_minor is None


def test_settled_but_unknown_is_unexpected():
    result = reconcile([], [rec(2, "X", 6000)])
    assert result.findings[0].kind is Kind.UNEXPECTED_IN_SETTLEMENT


def test_a_reference_settled_twice_is_matched_once_and_flagged_once():
    result = reconcile([LedgerEntry("A", 1000, "EUR")], [rec(2, "A", 1000), rec(5, "A", 1000)])
    assert result.matched == 1
    [finding] = result.findings
    assert finding.kind is Kind.DUPLICATE_IN_SETTLEMENT
    assert "line 5" in finding.note and "line 2" in finding.note


def test_findings_are_sorted_by_kind_then_reference():
    result = reconcile(
        [LedgerEntry("M2", 1, "EUR"), LedgerEntry("M1", 1, "EUR"), LedgerEntry("A", 1000, "EUR")],
        [rec(2, "Z", 1), rec(3, "A", 999)],
    )
    assert [(f.kind, f.reference) for f in result.findings] == [
        (Kind.AMOUNT_MISMATCH, "A"),
        (Kind.MISSING_IN_SETTLEMENT, "M1"),
        (Kind.MISSING_IN_SETTLEMENT, "M2"),
        (Kind.UNEXPECTED_IN_SETTLEMENT, "Z"),
    ]
