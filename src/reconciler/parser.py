"""Reads a daily settlement file sent by an acquiring bank.

Layout, one record per line, pipe separated:

    HDR|ACQ=NORTHBANK|DATE=2026-12-14|BATCH=000123
    TXN|REF=TX-20261214-0001|PAN=411111******1111|AMT=125.50|CUR=EUR|AUTH=A1B2C3
    TXN|REF=TX-20261214-0002|PAN=512345******4821|AMT=18.500|CUR=JOD|AUTH=B2C3D4
    TRL|COUNT=2|TOTALS=EUR:125.50;JOD:18.500

The trailer carries control totals (the record count and one amount total per currency),
so a cut or edited file is caught before anything is stored.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from .money import MoneyError, to_minor

AMOUNT = r"\d{1,9}(?:\.\d{1,3})?"
TOTAL = r"\d{1,12}(?:\.\d{1,3})?"
HEADER_RE = re.compile(
    r"^HDR\|ACQ=(?P<acquirer>[A-Z0-9]{2,20})\|DATE=(?P<date>\d{4}-\d{2}-\d{2})\|BATCH=(?P<batch>\d{6})$", re.ASCII
)
RECORD_RE = re.compile(
    r"^TXN\|REF=(?P<reference>[A-Z0-9-]{6,40})"
    r"\|PAN=(?P<pan>\d{6}\*{3,9}\d{4})"
    rf"\|AMT=(?P<amount>{AMOUNT})"
    r"\|CUR=(?P<currency>[A-Z]{3})"
    r"\|AUTH=(?P<auth_code>[A-Z0-9]{6})$",
    re.ASCII,
)
TRAILER_RE = re.compile(
    rf"^TRL\|COUNT=(?P<count>\d{{1,7}})\|TOTALS=(?P<totals>[A-Z]{{3}}:{TOTAL}(?:;[A-Z]{{3}}:{TOTAL})*)?$", re.ASCII
)
# Card data must arrive masked, and two structural rules keep a full card number (13 to 19 digits) out:
# 13 or more digits in a row anywhere refuse the whole file with a clear message, and no single field is
# wide enough to hold one (a reference or acquirer has at most 12 digits, an amount at most 9 before the
# point), so a number split by dashes, spaces or letters makes its record invalid. Either way the file is
# refused, and error messages never repeat a value from the file.
LONG_DIGIT_RUN_RE = re.compile(r"\d{13,}")
MAX_ID_DIGITS = 12


class SettlementFileError(ValueError):
    """The file cannot be trusted. Messages never repeat line content, which may hold card data."""

    def __init__(self, message: str, line: int | None = None):
        super().__init__(f"line {line}: {message}" if line else message)
        self.line = line


@dataclass(frozen=True)
class SettlementRecord:
    line_number: int
    reference: str
    masked_pan: str
    amount_minor: int
    currency: str
    auth_code: str

    @property
    def card_last4(self) -> str:
        return self.masked_pan[-4:]


@dataclass(frozen=True)
class SettlementFile:
    acquirer: str
    business_date: date
    batch_number: str
    records: list[SettlementRecord]


def parse_settlement(text: str) -> SettlementFile:
    lines = [(number, raw.strip()) for number, raw in enumerate(text.splitlines(), start=1)]
    lines = [(number, line) for number, line in lines if line]
    if not lines:
        raise SettlementFileError("the file is empty")

    for number, line in lines:
        if LONG_DIGIT_RUN_RE.search(line):
            raise SettlementFileError("contains an unmasked card number, the whole file was refused", number)

    header_line, header = lines[0]
    match = HEADER_RE.match(header)
    if not match:
        raise SettlementFileError("the first record must be a valid HDR header", header_line)
    if too_many_digits(match["acquirer"]):
        raise SettlementFileError(f"the acquirer has more than {MAX_ID_DIGITS} digits", header_line)
    try:
        business_date = date.fromisoformat(match["date"])
    except ValueError as exc:
        raise SettlementFileError("the header date is not a real date", header_line) from exc

    trailer_line, trailer = lines[-1]
    trailer_match = TRAILER_RE.match(trailer) if len(lines) > 1 else None
    if not trailer_match:
        raise SettlementFileError("the last record must be a valid TRL trailer", trailer_line)

    records: list[SettlementRecord] = []
    for number, line in lines[1:-1]:
        record = RECORD_RE.match(line)
        if not record:
            raise SettlementFileError("is not a valid TXN record", number)
        if too_many_digits(record["reference"]):
            raise SettlementFileError(f"the reference has more than {MAX_ID_DIGITS} digits", number)
        try:
            amount_minor = to_minor(record["amount"], record["currency"])
        except MoneyError as exc:
            raise SettlementFileError(str(exc), number) from exc
        records.append(
            SettlementRecord(
                line_number=number,
                reference=record["reference"],
                masked_pan=record["pan"],
                amount_minor=amount_minor,
                currency=record["currency"],
                auth_code=record["auth_code"],
            )
        )

    if int(trailer_match["count"]) != len(records):
        raise SettlementFileError(
            f"trailer says {trailer_match['count']} records but the file has {len(records)}", trailer_line
        )
    declared = _declared_totals(trailer_match["totals"], trailer_line)
    actual: Counter[str] = Counter()
    for r in records:
        actual[r.currency] += r.amount_minor
    if declared != dict(actual):
        raise SettlementFileError("trailer totals per currency do not match the records", trailer_line)

    return SettlementFile(
        acquirer=match["acquirer"],
        business_date=business_date,
        batch_number=match["batch"],
        records=records,
    )


def too_many_digits(value: str) -> bool:
    return sum(char.isdigit() for char in value) > MAX_ID_DIGITS


def _declared_totals(totals: str | None, line: int) -> dict[str, int]:
    declared: dict[str, int] = {}
    if not totals:
        return declared
    for part in totals.split(";"):
        currency, amount = part.split(":")
        if currency in declared:
            raise SettlementFileError(f"trailer lists {currency} twice", line)
        try:
            declared[currency] = to_minor(amount, currency)
        except MoneyError as exc:
            raise SettlementFileError(str(exc), line) from exc
    return declared
