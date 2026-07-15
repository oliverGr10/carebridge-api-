"""
Clients Module — Domain Entities.

Entidades de dominio: Client (aggregate root) y Patient.
Python puro — sin dependencias de infraestructura.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from app.shared.domain.entities import AggregateRoot


class ClientType(StrEnum):
    EMPRESA = "empresa"
    PERSONA_NATURAL = "persona_natural"


class DocumentType(StrEnum):
    DNI = "dni"
    PASAPORTE = "pasaporte"
    RUC = "ruc"


class Gender(StrEnum):
    MASCULINO = "masculino"
    FEMENINO = "femenino"


@dataclass
class Patient:
    """
    Paciente que recibe el servicio.

    Siempre asociado a un Client. Un Client puede tener N pacientes.
    Una ServiceOrder referencia siempre a un Patient.
    """

    id: UUID | None = None
    client_id: UUID = field(default_factory=lambda: UUID(int=0))
    organization_id: UUID = field(
        default_factory=lambda: UUID("00000000-0000-0000-0000-000000000001")
    )
    first_name: str = ""
    last_name: str = ""
    document_type: DocumentType | None = None
    document_number: str | None = None
    phone: str | None = None
    email: str | None = None
    gender: Gender | None = None
    birth_date: date | None = None
    address: str | None = None
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    notes: str | None = None
    is_active: bool = True

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass
class Client(AggregateRoot):
    """
    Cliente que solicita servicios de enfermería.

    Puede ser Empresa (con RUC) o Persona Natural (con DNI/Pasaporte).
    El tipo no se puede cambiar tras la creación (regla de negocio).
    """

    organization_id: UUID = field(
        default_factory=lambda: UUID("00000000-0000-0000-0000-000000000001")
    )
    client_type: ClientType = ClientType.PERSONA_NATURAL
    email: str = ""
    password_hash: str | None = None
    phone: str = ""
    landline: str | None = None
    address: str = ""
    address_reference: str | None = None
    latitude: float = 0.0
    longitude: float = 0.0
    origin: str = "backoffice"
    is_active: bool = True
    consent_given: bool = False
    consent_given_at: datetime | None = None
    # Persona Natural
    document_type: DocumentType | None = None
    document_number: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    gender: Gender | None = None
    birth_date: date | None = None
    # Empresa
    ruc: str | None = None
    business_name: str | None = None
    legal_rep_first_name: str | None = None
    legal_rep_last_name: str | None = None
    manager_first_name: str | None = None
    manager_last_name: str | None = None
    photo_url: str | None = None
    patients: list[Patient] = field(default_factory=list)
    created_by: UUID | None = None

    @property
    def display_name(self) -> str:
        """Nombre para mostrar según tipo de cliente."""
        if self.client_type == ClientType.EMPRESA:
            return self.business_name or ""
        return f"{self.first_name or ''} {self.last_name or ''}".strip()
