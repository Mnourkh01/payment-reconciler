import logging
from datetime import date, datetime

import strawberry
from flask import current_app
from graphql import GraphQLError
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from strawberry.extensions import MaskErrors
from strawberry.types import ExecutionContext

from . import services
from .db import get_session
from .engine import KIND_ORDER, Kind
from .models import Discrepancy, SettlementBatch
from .money import format_minor

logger = logging.getLogger(__name__)

DiscrepancyKind = strawberry.enum(Kind, name="DiscrepancyKind")


def _money(minor: int | None, currency: str | None) -> str | None:
    return None if minor is None or currency is None else format_minor(minor, currency)


@strawberry.type
class DiscrepancyNode:
    id: int
    kind: DiscrepancyKind
    reference: str
    expected_amount: str | None
    settled_amount: str | None
    note: str
    resolved: bool
    resolution_note: str | None
    resolved_at: datetime | None

    @classmethod
    def from_row(cls, row: Discrepancy) -> "DiscrepancyNode":
        return cls(
            id=row.id,
            kind=Kind(row.kind),
            reference=row.reference,
            expected_amount=_money(row.expected_minor, row.expected_currency),
            settled_amount=_money(row.settled_minor, row.settled_currency),
            note=row.note,
            resolved=row.resolved,
            resolution_note=row.resolution_note,
            resolved_at=row.resolved_at,
        )


@strawberry.type
class KindCount:
    kind: DiscrepancyKind
    total: int
    open: int


@strawberry.type
class Batch:
    id: int
    acquirer: str
    business_date: date
    batch_number: str
    file_name: str
    imported_at: datetime
    record_count: int
    matched_count: int
    discrepancy_count: int
    open_count: int
    counts: list[KindCount]

    @classmethod
    def from_row(cls, row: SettlementBatch) -> "Batch":
        items = row.discrepancies
        return cls(
            id=row.id,
            acquirer=row.acquirer,
            business_date=row.business_date,
            batch_number=row.batch_number,
            file_name=row.file_name,
            imported_at=row.imported_at,
            record_count=row.record_count,
            matched_count=row.matched_count,
            discrepancy_count=len(items),
            open_count=sum(1 for d in items if not d.resolved),
            counts=[
                KindCount(
                    kind=kind,
                    total=sum(1 for d in items if d.kind == kind),
                    open=sum(1 for d in items if d.kind == kind and not d.resolved),
                )
                for kind in KIND_ORDER
            ],
        )


@strawberry.type
class ImportResult:
    batch: Batch
    already_imported: bool


@strawberry.type
class Query:
    @strawberry.field(description="Imported settlement files, newest business day first.")
    def batches(self, limit: int = 30) -> list[Batch]:
        rows = get_session().scalars(
            select(SettlementBatch)
            .options(selectinload(SettlementBatch.discrepancies))
            .order_by(SettlementBatch.business_date.desc(), SettlementBatch.id.desc())
            .limit(max(1, min(limit, 100)))
        )
        return [Batch.from_row(row) for row in rows]

    @strawberry.field
    def batch(self, id: int) -> Batch | None:
        row = get_session().get(SettlementBatch, id)
        return Batch.from_row(row) if row else None

    @strawberry.field(description="Discrepancies of one batch, optionally one kind or only the open ones.")
    def discrepancies(
        self, batch_id: int, kind: DiscrepancyKind | None = None, open_only: bool = False
    ) -> list[DiscrepancyNode]:
        query = select(Discrepancy).where(Discrepancy.batch_id == batch_id)
        if kind is not None:
            query = query.where(Discrepancy.kind == kind.value)
        if open_only:
            query = query.where(Discrepancy.resolved.is_(False))
        return [DiscrepancyNode.from_row(row) for row in get_session().scalars(query.order_by(Discrepancy.id))]


@strawberry.type
class Mutation:
    @strawberry.mutation(description="Import one settlement file and reconcile it against our records.")
    def import_settlement(self, file_name: str, content: str) -> ImportResult:
        outcome = services.import_settlement(
            get_session(), file_name, content.encode("utf-8"), current_app.config["MAX_FILE_BYTES"]
        )
        return ImportResult(batch=Batch.from_row(outcome.batch), already_imported=outcome.already_imported)

    @strawberry.mutation(description="Close a discrepancy with a note saying what was done.")
    def resolve_discrepancy(self, id: int, note: str) -> DiscrepancyNode:
        return DiscrepancyNode.from_row(services.resolve_discrepancy(get_session(), id, note))


def _classify(error: GraphQLError) -> str:
    """business: our own refusal, safe message. client: a bad query or variable. crash: a bug or an outage."""
    original = error.original_error
    # graphql-core wraps bad variables and arguments in a GraphQLError that points at the query (nodes set);
    # one without nodes, raised while building the answer (an Int out of range, say), is a bug.
    if original is None or (isinstance(original, GraphQLError) and (error.path is None or original.nodes)):
        return "client"
    if isinstance(original, services.DomainError):
        return "business"
    return "crash"


def _is_unexpected(error: GraphQLError) -> bool:
    return _classify(error) == "crash"


class ReconcilerSchema(strawberry.Schema):
    def process_errors(self, errors: list[GraphQLError], execution_context: ExecutionContext | None = None) -> None:
        # The default logger prints the query and the error text, and GraphQL errors repeat the values that were
        # sent, which for a refused file can be a card number. Only our own messages are logged as text.
        for error in errors:
            kind = _classify(error)
            if kind == "business":
                logger.info("GraphQL request refused: %s", error.message)
            elif kind == "client":
                logger.info("GraphQL request invalid at path %s", error.path)
            else:
                logger.error("GraphQL resolver failed at path %s", error.path, exc_info=error.original_error)


schema = ReconcilerSchema(
    query=Query,
    mutation=Mutation,
    extensions=[lambda: MaskErrors(should_mask_error=_is_unexpected)],
)
