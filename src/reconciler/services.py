"""Use cases: import a settlement file, resolve a discrepancy, import a whole inbox folder."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .engine import LedgerEntry, reconcile
from .models import Discrepancy, SettlementBatch, Transaction, utcnow
from .parser import MAX_ID_DIGITS, SettlementFileError, parse_settlement, too_many_digits


class DomainError(Exception):
    """An expected business error whose message is safe to show to the user."""

    status = 400


class InvalidFile(DomainError):
    status = 422

    def __init__(self, message: str, line: int | None = None):
        super().__init__(message)
        self.line = line


class FileTooLarge(DomainError):
    status = 413


class Conflict(DomainError):
    status = 409


class NotFound(DomainError):
    status = 404


@dataclass(frozen=True)
class ImportOutcome:
    batch: SettlementBatch
    already_imported: bool


def import_settlement(session: Session, file_name: str, content: bytes, max_bytes: int) -> ImportOutcome:
    if len(content) > max_bytes:
        raise FileTooLarge(f"the file is larger than {max_bytes:,} bytes")
    file_name = Path(file_name or "upload.txt").name[:200]
    if too_many_digits(file_name):
        raise InvalidFile(f"the file name has more than {MAX_ID_DIGITS} digits, rename the file")
    digest = hashlib.sha256(content).hexdigest()

    # The same file twice (a retry, a double click, a re-run of the nightly job) is not an error.
    existing = session.scalar(select(SettlementBatch).where(SettlementBatch.file_sha256 == digest))
    if existing is not None:
        return ImportOutcome(existing, already_imported=True)

    try:
        parsed = parse_settlement(content.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise InvalidFile("the file is not UTF-8 text") from exc
    except SettlementFileError as exc:
        raise InvalidFile(str(exc), exc.line) from exc

    clash = session.scalar(
        select(SettlementBatch).where(
            SettlementBatch.acquirer == parsed.acquirer,
            SettlementBatch.business_date == parsed.business_date,
        )
    )
    if clash is not None:
        raise Conflict(
            f"{parsed.acquirer} already has a different settlement file for {parsed.business_date} "
            f"(batch {clash.batch_number}, imported from {clash.file_name})"
        )

    ledger = session.scalars(
        select(Transaction).where(
            Transaction.acquirer == parsed.acquirer,
            Transaction.business_date == parsed.business_date,
        )
    )
    result = reconcile(
        (LedgerEntry(t.reference, t.amount_minor, t.currency) for t in ledger),
        parsed.records,
    )

    batch = SettlementBatch(
        acquirer=parsed.acquirer,
        business_date=parsed.business_date,
        batch_number=parsed.batch_number,
        file_name=file_name,
        file_sha256=digest,
        record_count=len(parsed.records),
        matched_count=result.matched,
        discrepancies=[
            Discrepancy(
                kind=f.kind.value,
                reference=f.reference,
                expected_minor=f.expected_minor,
                expected_currency=f.expected_currency,
                settled_minor=f.settled_minor,
                settled_currency=f.settled_currency,
                note=f.note,
            )
            for f in result.findings
        ],
    )
    session.add(batch)
    try:
        session.commit()
    except IntegrityError:
        # Two imports raced each other. If the winner stored this exact file, report it as done.
        session.rollback()
        winner = session.scalar(select(SettlementBatch).where(SettlementBatch.file_sha256 == digest))
        if winner is not None:
            return ImportOutcome(winner, already_imported=True)
        raise Conflict(f"{parsed.acquirer} already has a settlement file for {parsed.business_date}") from None
    return ImportOutcome(batch, already_imported=False)


def resolve_discrepancy(session: Session, discrepancy_id: int, note: str) -> Discrepancy:
    note = (note or "").strip()
    if not 3 <= len(note) <= 500:
        raise DomainError("the resolution note must be 3 to 500 characters")
    row = session.get(Discrepancy, discrepancy_id, with_for_update=True)
    if row is None:
        raise NotFound(f"discrepancy {discrepancy_id} does not exist")
    if row.resolved:
        raise Conflict(f"discrepancy {discrepancy_id} is already resolved")
    row.resolved = True
    row.resolution_note = note
    row.resolved_at = utcnow()
    session.commit()
    return row


def import_folder(session: Session, folder: Path, max_bytes: int) -> list[dict]:
    """Import every .txt file in a folder. Safe to run again and again: known files are skipped."""
    report = []
    for path in sorted(p for p in folder.glob("*.txt") if p.is_file()):
        try:
            with path.open("rb") as handle:
                content = handle.read(max_bytes + 1)  # never read more than the limit allows
            outcome = import_settlement(session, path.name, content, max_bytes)
            status = "already imported" if outcome.already_imported else "imported"
            report.append({"file": path.name, "status": status, "batchId": outcome.batch.id})
        except DomainError as exc:
            session.rollback()
            report.append({"file": path.name, "status": "rejected", "reason": str(exc)})
        except OSError as exc:
            # One unreadable file must not stop the rest of the night's files.
            session.rollback()
            report.append(
                {
                    "file": path.name,
                    "status": "rejected",
                    "reason": f"cannot read the file ({exc.strerror or type(exc).__name__})",
                }
            )
    return report
