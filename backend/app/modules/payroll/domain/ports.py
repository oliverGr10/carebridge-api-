"""
Payroll Module — Domain Ports.
"""

from abc import ABC, abstractmethod
from uuid import UUID

from app.modules.payroll.domain.entities import PayrollEntry, PayrollPeriod


class PayrollRepository(ABC):
    @abstractmethod
    async def get_or_create_period(
        self, organization_id: UUID, *, year: int, month: int
    ) -> PayrollPeriod: ...

    @abstractmethod
    async def list_periods(self, organization_id: UUID) -> list[PayrollPeriod]: ...

    @abstractmethod
    async def get_period_by_id(self, period_id: UUID) -> PayrollPeriod | None: ...

    @abstractmethod
    async def get_entry(self, period_id: UUID, staff_id: UUID) -> PayrollEntry | None: ...

    @abstractmethod
    async def upsert_entry(self, entry: PayrollEntry) -> PayrollEntry: ...

    @abstractmethod
    async def update_entry_overrides(
        self,
        entry_id: UUID,
        *,
        extra_shifts: int | None,
        discount_shifts: int | None,
        notes: str | None,
    ) -> PayrollEntry: ...
