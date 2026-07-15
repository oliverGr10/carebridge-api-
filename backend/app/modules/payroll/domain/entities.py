from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass
class PayrollPeriod:
    id: UUID | None = None
    organization_id: UUID | None = None
    year: int = 0
    month: int = 0
    is_closed: bool = False
    closed_at: datetime | None = None
    created_at: datetime | None = None


@dataclass
class PayrollEntry:
    """Línea de planilla de un trabajador para un período."""

    id: UUID | None = None
    period_id: UUID | None = None
    staff_id: UUID | None = None
    total_shifts: int = 0
    sunday_shifts: int = 0
    holiday_shifts: int = 0
    procedures_count: int = 0
    extra_shifts: int = 0
    discount_shifts: int = 0
    gross_amount: float = 0.0
    deductions: float = 0.0
    net_amount: float = 0.0
    regular_amount: float = 0.0
    sunday_amount: float = 0.0
    holiday_amount: float = 0.0
    procedures_amount: float = 0.0
    notes: str | None = None
    calculated_at: datetime | None = None
