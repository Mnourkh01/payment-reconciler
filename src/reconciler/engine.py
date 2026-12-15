"""Matches what the bank settled against what we recorded. Pure logic, no database."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .money import format_minor
from .parser import SettlementRecord


class Kind(StrEnum):
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    MISSING_IN_SETTLEMENT = "MISSING_IN_SETTLEMENT"
    UNEXPECTED_IN_SETTLEMENT = "UNEXPECTED_IN_SETTLEMENT"
    DUPLICATE_IN_SETTLEMENT = "DUPLICATE_IN_SETTLEMENT"


KIND_ORDER = list(Kind)


@dataclass(frozen=True)
class LedgerEntry:
    reference: str
    amount_minor: int
    currency: str


@dataclass(frozen=True)
class Finding:
    kind: Kind
    reference: str
    expected_minor: int | None
    expected_currency: str | None
    settled_minor: int | None
    settled_currency: str | None
    note: str


@dataclass
class ReconciliationResult:
    matched: int = 0
    findings: list[Finding] = field(default_factory=list)


def reconcile(ledger: Iterable[LedgerEntry], records: Iterable[SettlementRecord]) -> ReconciliationResult:
    expected = {entry.reference: entry for entry in ledger}
    first_seen: dict[str, int] = {}
    result = ReconciliationResult()

    for record in records:
        if record.reference in first_seen:
            result.findings.append(
                Finding(
                    Kind.DUPLICATE_IN_SETTLEMENT,
                    record.reference,
                    None,
                    None,
                    record.amount_minor,
                    record.currency,
                    f"settled again on line {record.line_number}, first on line {first_seen[record.reference]}",
                )
            )
            continue
        first_seen[record.reference] = record.line_number

        entry = expected.get(record.reference)
        if entry is None:
            result.findings.append(
                Finding(
                    Kind.UNEXPECTED_IN_SETTLEMENT,
                    record.reference,
                    None,
                    None,
                    record.amount_minor,
                    record.currency,
                    "settled by the bank but not in our records",
                )
            )
        elif entry.currency != record.currency or entry.amount_minor != record.amount_minor:
            result.findings.append(
                Finding(
                    Kind.AMOUNT_MISMATCH,
                    record.reference,
                    entry.amount_minor,
                    entry.currency,
                    record.amount_minor,
                    record.currency,
                    f"we recorded {format_minor(entry.amount_minor, entry.currency)}, "
                    f"the bank settled {format_minor(record.amount_minor, record.currency)}",
                )
            )
        else:
            result.matched += 1

    for reference, entry in expected.items():
        if reference not in first_seen:
            result.findings.append(
                Finding(
                    Kind.MISSING_IN_SETTLEMENT,
                    reference,
                    entry.amount_minor,
                    entry.currency,
                    None,
                    None,
                    "captured by us but not paid by the bank",
                )
            )

    result.findings.sort(key=lambda f: (KIND_ORDER.index(f.kind), f.reference))
    return result
