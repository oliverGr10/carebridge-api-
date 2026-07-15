"""
Payroll Module — Infrastructure: SQLAlchemy Models.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base


class PayrollPeriodModel(Base):
    __tablename__ = "payroll_periods"
    __table_args__ = (UniqueConstraint("organization_id", "year", "month"),)

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    is_closed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class PayrollEntryModel(Base):
    __tablename__ = "payroll_entries"
    __table_args__ = (UniqueConstraint("period_id", "staff_id"),)

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    period_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("payroll_periods.id"), nullable=False
    )
    staff_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("staff.id"), nullable=False
    )
    total_shifts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    sunday_shifts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    holiday_shifts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    procedures_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    extra_shifts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    discount_shifts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    gross_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0"
    )
    deductions: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    net_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    # Desglose de gross_amount por concepto (para mostrar el detalle sin que el
    # frontend tenga que re-derivar la fórmula).
    regular_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0"
    )
    sunday_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0"
    )
    holiday_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0"
    )
    procedures_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0"
    )
    notes: Mapped[str | None] = mapped_column(Text)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
