"""
Catalog Module — Domain Entities.

Jerarquía: ServiceCategory → Service → ServiceType (procedimiento concreto).
"""

from dataclasses import dataclass, field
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


@dataclass
class ServiceType:
    """Tipo de Servicio — procedimiento concreto con precio."""

    id: UUID | None = None
    service_id: UUID | None = None
    name: str = ""
    description: str | None = None
    price: float | None = None
    profession: Profession = Profession.ENFERMERA
    level: ServiceLevel = ServiceLevel.NIVEL_1
    sunday_surcharge_percent: float = 0.0
    requires_material: bool = False
    requires_substance: bool = False
    is_active: bool = True
    sort_order: int = 0


@dataclass
class Service:
    """Servicio (ej. Colocación de sondas, Endovenosos)."""

    id: UUID | None = None
    category_id: UUID | None = None
    name: str = ""
    is_active: bool = True
    sort_order: int = 0
    service_types: list[ServiceType] = field(default_factory=list)


@dataclass
class ServiceCategory(AggregateRoot):
    """Categoría de Servicio (ej. Procedimientos de enfermería)."""

    organization_id: UUID = field(
        default_factory=lambda: UUID("00000000-0000-0000-0000-000000000001")
    )
    name: str = ""
    is_active: bool = True
    sort_order: int = 0
    services: list[Service] = field(default_factory=list)
