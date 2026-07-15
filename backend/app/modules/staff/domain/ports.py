"""
Staff Module — Domain Ports.
"""

from abc import ABC, abstractmethod
from datetime import date
from uuid import UUID

from app.modules.staff.domain.entities import (
    ShiftType,
    Staff,
    StaffAvailability,
    StaffProcedureRate,
    StaffShift,
)


class StaffRepository(ABC):
    @abstractmethod
    async def get_by_id(self, staff_id: UUID) -> Staff | None: ...

    @abstractmethod
    async def get_by_email(self, email: str, organization_id: UUID) -> Staff | None: ...

    @abstractmethod
    async def get_by_document_number(
        self, document_number: str, organization_id: UUID
    ) -> Staff | None: ...

    @abstractmethod
    async def save(self, staff: Staff) -> Staff: ...

    @abstractmethod
    async def save_bank_account(
        self, staff_id: UUID, *, bank_name: str, account_number: str, cci: str | None
    ) -> Staff: ...

    @abstractmethod
    async def save_rate(
        self,
        staff_id: UUID,
        *,
        hourly_rate: float,
        shift_rate: float,
        sunday_surcharge_percent: float,
        created_by: UUID | None = None,
    ) -> Staff: ...

    @abstractmethod
    async def list_procedure_rates(self, staff_id: UUID) -> list[StaffProcedureRate]: ...

    @abstractmethod
    async def save_procedure_rate(
        self, staff_id: UUID, *, service_type_id: UUID, rate: float
    ) -> StaffProcedureRate: ...

    @abstractmethod
    async def delete(self, staff_id: UUID) -> None: ...

    @abstractmethod
    async def list_all(
        self,
        organization_id: UUID,
        *,
        profession: str | None = None,
        search: str | None = None,
        is_active: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Staff], int]: ...


class StaffShiftRepository(ABC):
    @abstractmethod
    async def list_by_staff(
        self, staff_id: UUID, date_from: date | None = None, date_to: date | None = None
    ) -> list[StaffShift]: ...

    @abstractmethod
    async def save(self, shift: StaffShift) -> StaffShift: ...

    @abstractmethod
    async def delete(self, shift_id: UUID) -> None: ...

    @abstractmethod
    async def sync_from_appointment(
        self,
        appointment_id: UUID,
        *,
        staff_id: UUID,
        client_id: UUID | None,
        shift_date: date,
        shift: ShiftType,
    ) -> None: ...

    @abstractmethod
    async def delete_by_appointment(self, appointment_id: UUID) -> None: ...


class StaffAvailabilityRepository(ABC):
    @abstractmethod
    async def list_by_staff(
        self, staff_id: UUID, year: int, month: int
    ) -> list[StaffAvailability]: ...

    @abstractmethod
    async def upsert(self, availability: StaffAvailability) -> StaffAvailability: ...

    @abstractmethod
    async def delete(self, availability_id: UUID) -> None: ...
