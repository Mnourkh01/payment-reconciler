from datetime import UTC, date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Transaction(Base):
    """A payment we captured. This is our side of the books."""

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    acquirer: Mapped[str] = mapped_column(String(20), index=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    merchant: Mapped[str] = mapped_column(String(80))
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    card_last4: Mapped[str] = mapped_column(String(4))


class SettlementBatch(Base):
    """One imported settlement file. One file per acquirer per business day."""

    __tablename__ = "settlement_batches"
    __table_args__ = (UniqueConstraint("acquirer", "business_date", name="uq_batch_acquirer_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    acquirer: Mapped[str] = mapped_column(String(20))
    business_date: Mapped[date] = mapped_column(Date)
    batch_number: Mapped[str] = mapped_column(String(6))
    file_name: Mapped[str] = mapped_column(String(200))
    file_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    record_count: Mapped[int]
    matched_count: Mapped[int]
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    discrepancies: Mapped[list["Discrepancy"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="Discrepancy.id"
    )


class Discrepancy(Base):
    """Something that did not match and needs a person to look at it."""

    __tablename__ = "discrepancies"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("settlement_batches.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    reference: Mapped[str] = mapped_column(String(40))
    expected_minor: Mapped[int | None] = mapped_column(BigInteger)
    expected_currency: Mapped[str | None] = mapped_column(String(3))
    settled_minor: Mapped[int | None] = mapped_column(BigInteger)
    settled_currency: Mapped[str | None] = mapped_column(String(3))
    note: Mapped[str] = mapped_column(String(200))
    resolved: Mapped[bool] = mapped_column(default=False)
    resolution_note: Mapped[str | None] = mapped_column(String(500))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    batch: Mapped[SettlementBatch] = relationship(back_populates="discrepancies")
