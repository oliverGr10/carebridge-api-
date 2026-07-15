"""
Shared Domain — Entidades base.

Define las clases abstractas que heredan TODAS las entidades de dominio del sistema.
Patrón: Layer Supertype (Fowler) — evita duplicar id/timestamps en cada entidad.
"""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4


@dataclass
class Entity:
    """
    Clase base para toda entidad de dominio.

    Una entidad tiene identidad (id) que la distingue de otras instancias
    con los mismos atributos. Dos entidades son iguales si y solo si tienen el mismo id.
    """

    id: UUID = field(default_factory=uuid4)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Entity):
            return NotImplemented
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)


@dataclass
class AggregateRoot(Entity):
    """
    Raíz de agregado — entidad principal que controla la consistencia
    de un grupo de entidades relacionadas.

    Ejemplo: ServiceOrder es aggregate root de sus Appointments.
    Solo se persiste/recupera a través de su propio repositorio.
    """

    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
