"""
Staff Module — Domain Entities.

Entidades: Staff (aggregate root), StaffBankAccount, StaffRate, StaffShift.
Python puro — sin dependencias de infraestructura.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from app.shared.domain.entities import AggregateRoot


class Profession(StrEnum):
    ENFERMERA = "enfermera"
    TECNICO = "tecnico"


class ServiceLevel(StrEnum):
    NIVEL_1 = "nivel_1"
    NIVEL_2 = "nivel_2"
    NIVEL_3 = "nivel_3"


class ShiftType(StrEnum):
    MANANA = "manana"
    TARDE = "tarde"
    NOCHE = "noche"
    MANANA_TARDE = "manana_tarde"
    MANANA_TARDE_NOCHE = "manana_tarde_noche"
    TARDE_NOCHE = "tarde_noche"
    NOCHE_MANANA = "noche_manana"
    NO_DISPONIBLE = "no_disponible"


@dataclass
class StaffBankAccount:
    """Cuenta bancaria (datos sensibles: solo últimos 4 dígitos visibles)."""

    id: UUID | None = None
    staff_id: UUID | None = None
    bank_name: str = ""
    account_number_encrypted: str = ""
    account_number_last4: str = ""
    cci_encrypted: str | None = None
    cci_last4: str | None = None


@dataclass
class StaffRate:
    """Tarifa vigente del personal (versionada por fecha)."""

    id: UUID | None = None
    staff_id: UUID | None = None
    hourly_rate: float = 0.0
    shift_rate: float = 0.0
    sunday_surcharge_percent: float = 0.0
    effective_from: date = field(default_factory=date.today)
    effective_until: date | None = None


@dataclass
class StaffProcedureRate:
    """Tarifa individual por procedimiento (service_type), versionada por fecha."""

    id: UUID | None = None
    staff_id: UUID | None = None
    service_type_id: UUID | None = None
    rate: float = 0.0
    effective_from: date = field(default_factory=date.today)
    effective_until: date | None = None


@dataclass
class StaffShift:
    """Jornada: asigna un staff a un cliente en una fecha/turno (lo gestiona el backoffice)."""

    id: UUID | None = None
    staff_id: UUID | None = None
    client_id: UUID | None = None
    date: date = field(default_factory=date.today)
    shift: ShiftType = ShiftType.MANANA
    appointment_id: UUID | None = None


@dataclass
class StaffAvailability:
    """Disponibilidad que declara el propio colaborador, sin cliente asignado."""

    id: UUID | None = None
    staff_id: UUID | None = None
    date: date = field(default_factory=date.today)
    shift: ShiftType = ShiftType.MANANA


@dataclass
class Staff(AggregateRoot):
    """
    Personal de enfermería/técnico.

    Aggregate root: controla bank_account, rates y shifts.
    """

    organization_id: UUID = field(
        default_factory=lambda: UUID("00000000-0000-0000-0000-000000000001")
    )
    profession: Profession = Profession.ENFERMERA
    document_type: str = "dni"
    document_number: str = ""
    first_name: str = ""
    last_name: str = ""
    address: str | None = None
    address_reference: str | None = None
    gender: str = "femenino"
    birth_date: date | None = None
    phone: str = ""
    email: str = ""
    password_hash: str | None = None
    work_experience: str | None = None
    education: str | None = None
    cv_file_url: str | None = None
    photo_url: str | None = None
    levels: list[ServiceLevel] = field(default_factory=list)
    origin: str = "backoffice"
    is_active: bool = True
    consent_given: bool = False
    consent_given_at: datetime | None = None
    created_by: UUID | None = None
    bank_account: StaffBankAccount | None = None
    current_rate: StaffRate | None = None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"
