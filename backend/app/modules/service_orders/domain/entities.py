"""
Service Orders Module — Domain Entities.

Núcleo del negocio: Orden de Servicio + Citas + Máquina de Estados.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.shared.domain.entities import AggregateRoot
from app.shared.domain.exceptions import InvalidTransitionError


class OrderStatus(StrEnum):
    PENDIENTE = "pendiente"
    PENDIENTE_ASIGNAR_MANUALMENTE = "pendiente_asignar_manualmente"
    ASIGNADO = "asignado"
    COMPLETADO = "completado"
    CANCELADO = "cancelado"
    RECHAZADO = "rechazado"


class AppointmentStatus(StrEnum):
    PENDIENTE = "pendiente"
    ASIGNADO = "asignado"
    EN_PROGRESO = "en_progreso"
    COMPLETADO = "completado"
    CANCELADO = "cancelado"


class OrderStateMachine:
    """
    Máquina de estados explícita para Órdenes de Servicio.

    Corrige Bug #6/S-17: define transiciones permitidas.
    Una orden Completada NO puede cancelarse.
    """

    ALLOWED_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
        OrderStatus.PENDIENTE: {
            OrderStatus.ASIGNADO,
            OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE,
            OrderStatus.CANCELADO,
            OrderStatus.RECHAZADO,
        },
        OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE: {
            OrderStatus.ASIGNADO,
            OrderStatus.CANCELADO,
        },
        OrderStatus.ASIGNADO: {
            OrderStatus.COMPLETADO,
            OrderStatus.CANCELADO,
            # Nueva transición (2026-07-14): cuando el personal cancela su
            # propia cita y era la única activa de la orden, vuelve a
            # "pendiente asignar manualmente" para que un admin reasigne —
            # antes esta transición no existía, `asignado` solo podía
            # avanzar a completado/cancelado.
            OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE,
        },
        OrderStatus.COMPLETADO: set(),  # Estado final
        OrderStatus.CANCELADO: set(),  # Estado final
        OrderStatus.RECHAZADO: set(),  # Estado final
    }

    @classmethod
    def validate_transition(cls, current: OrderStatus, target: OrderStatus) -> None:
        """Lanza InvalidTransitionError si la transición no está permitida."""
        allowed = cls.ALLOWED_TRANSITIONS.get(current, set())
        if target not in allowed:
            raise InvalidTransitionError(current.value, target.value)


@dataclass
class Appointment:
    """Cita individual dentro de una Orden."""

    id: UUID | None = None
    order_id: UUID | None = None
    staff_id: UUID | None = None
    service_type_id: UUID | None = None
    scheduled_at: datetime | None = None
    price: float = 0.0
    status: AppointmentStatus = AppointmentStatus.PENDIENTE
    check_in_at: datetime | None = None
    check_out_at: datetime | None = None
    rating: int | None = None
    rating_comment: str | None = None


@dataclass
class ServiceOrder(AggregateRoot):
    """
    Orden de Servicio — aggregate root del módulo.

    Controla sus Citas y la máquina de estados.
    """

    organization_id: UUID = field(
        default_factory=lambda: UUID("00000000-0000-0000-0000-000000000001")
    )
    order_number: int | None = None
    client_id: UUID | None = None
    patient_id: UUID | None = None
    service_category_id: UUID | None = None
    service_id: UUID | None = None
    service_type_id: UUID | None = None
    level: str | None = None
    status: OrderStatus = OrderStatus.PENDIENTE
    total: float = 0.0
    voucher_type: str | None = None
    address: str = ""
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    origin: str = "backoffice"
    notes: str | None = None
    substance_id: UUID | None = None
    frequency: str | None = None
    cancelled_reason: str | None = None
    cancelled_at: datetime | None = None
    cancelled_by: UUID | None = None
    created_by: UUID | None = None
    appointments: list[Appointment] = field(default_factory=list)

    def change_status(
        self, new_status: OrderStatus, by: UUID | None = None, reason: str | None = None
    ) -> None:
        """Cambia el estado validando la transición."""
        OrderStateMachine.validate_transition(self.status, new_status)
        self.status = new_status
        if new_status == OrderStatus.CANCELADO:
            self.cancelled_at = datetime.utcnow()
            self.cancelled_by = by
            self.cancelled_reason = reason
