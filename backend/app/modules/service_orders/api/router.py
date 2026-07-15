"""
Service Orders Module — API Router.

Endpoints:
  GET    /api/v1/orders                       → Listar órdenes (filtros, paginación)
  POST   /api/v1/orders                       → Crear orden (pantalla puente backoffice)
  GET    /api/v1/orders/{id}                  → Ver orden con citas e historial
  PATCH  /api/v1/orders/{id}/status           → Cambiar estado (máquina de estados)
  POST   /api/v1/orders/{id}/appointments     → Agregar cita
  PATCH  /api/v1/appointments/{id}            → Actualizar cita (check-in/out, rating)
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import NamedTuple
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, select, update

from app.api.dependencies import CurrentAdminId, CurrentPrincipal, DbSession, PermissionChecker
from app.modules.accounts.infrastructure.models import AdminModel
from app.modules.catalog.infrastructure.models import ServiceModel, ServiceTypeModel
from app.modules.clients.infrastructure.models import ClientModel, PatientModel
from app.modules.clients.infrastructure.repository import SqlAlchemyPatientRepository
from app.modules.notifications.application.use_cases.notify_event import notify_event
from app.modules.service_orders.domain.entities import (
    Appointment,
    AppointmentStatus,
    OrderStatus,
    ServiceOrder,
)
from app.modules.service_orders.infrastructure.repository import SqlAlchemyOrderRepository
from app.modules.staff.domain.entities import ShiftType
from app.modules.staff.infrastructure.models import StaffModel, StaffShiftModel
from app.modules.staff.infrastructure.repository import SqlAlchemyShiftRepository
from app.shared.domain.exceptions import (
    EntityNotFoundError,
    ErrorCode,
    InvalidTransitionError,
    ValidationError,
)
from app.shared.timezone import lima_day_bounds_utc, to_lima

# Estados terminales: reasignar personal ya no debería alterar el trabajo
# realizado (afecta Planilla e historial del colaborador).
_ORDER_TERMINAL_STATUSES = {OrderStatus.COMPLETADO, OrderStatus.CANCELADO, OrderStatus.RECHAZADO}
_APPOINTMENT_TERMINAL_STATUSES = {AppointmentStatus.COMPLETADO, AppointmentStatus.CANCELADO}

router = APIRouter(prefix="/orders", tags=["Órdenes de Servicio"])

# Sin prefijo "/orders": las citas se actualizan por su propio id, no anidadas
# bajo una orden. Antes vivía por error dentro de `router` y quedaba montado en
# /api/v1/orders/appointments/{id} en vez de /api/v1/appointments/{id}.
appointments_router = APIRouter(tags=["Órdenes de Servicio"])

# Sin prefijo — rutas `/me/*` literales (convención del proyecto, ver
# app/modules/mobile_auth/api/router.py). Registrado aparte en v1/router.py.
me_router = APIRouter(tags=["Órdenes de Servicio"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


# ============================================================
# SCHEMAS
# ============================================================


class CreateOrderRequest(BaseModel):
    """Pantalla puente: crear orden manualmente desde backoffice.

    `total` es aceptado por compatibilidad con el formulario existente pero
    **se ignora**: el total real siempre se calcula server-side desde el
    precio del tipo de servicio (bug de auditoría — antes se confiaba en el
    valor del body, permitiendo manipular el precio de una orden).
    """

    client_id: UUID
    patient_id: UUID
    service_category_id: UUID | None = None
    service_id: UUID | None = None
    service_type_id: UUID | None = None
    level: str | None = Field(default=None, description="nivel_1|nivel_2|nivel_3")
    total: float = Field(
        default=0.0, deprecated=True, description="Ignorado — se calcula server-side"
    )
    voucher_type: str | None = Field(default=None, description="boleta|factura")
    address: str
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    notes: str | None = None
    substance_id: UUID | None = Field(
        default=None,
        description="Requerido si el tipo de servicio elegido tiene requires_substance=true",
    )
    frequency: str | None = Field(
        default=None, description="Ej. 'cada 8 horas' — texto libre, acompaña a substance_id"
    )


class ChangeStatusRequest(BaseModel):
    """Cambiar estado de una orden."""

    new_status: str = Field(
        description="pendiente|pendiente_asignar_manualmente|asignado|completado|cancelado|rechazado"
    )
    reason: str | None = None


class CreateAppointmentRequest(BaseModel):
    staff_id: UUID | None = None
    service_type_id: UUID | None = None
    scheduled_at: datetime
    price: float = 0.0

    @field_validator("scheduled_at")
    @classmethod
    def scheduled_at_must_be_future(cls, value: datetime) -> datetime:
        now = datetime.now(UTC)
        # Naive → asumido UTC (mismo criterio que `to_lima()`), para no
        # rechazar por error un datetime sin tzinfo explícito.
        compare = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        if compare <= now:
            raise ValueError("La cita debe programarse en una fecha/hora futura")
        return value


class UpdateAppointmentRequest(BaseModel):
    staff_id: UUID | None = None
    status: str | None = None
    check_in_at: datetime | None = None
    check_out_at: datetime | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    rating_comment: str | None = None


class AppointmentResponse(BaseModel):
    id: UUID
    order_id: UUID
    staff_id: UUID | None = None
    staff_name: str | None = None
    staff_photo_url: str | None = None
    service_type_id: UUID | None = None
    scheduled_at: str
    price: float
    status: str
    check_in_at: str | None = None
    check_out_at: str | None = None
    rating: int | None = None
    rating_comment: str | None = None


class OrderSummary(BaseModel):
    id: UUID
    order_number: int | None = None
    client_id: UUID
    client_name: str | None = None
    patient_id: UUID
    patient_name: str | None = None
    service_id: UUID | None = None
    service_name: str | None = None
    service_type_id: UUID | None = None
    service_type_name: str | None = None
    assigned_staff_names: list[str] = []
    next_appointment_at: str | None = None
    address: str
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    status: str
    total: float
    origin: str
    created_at: str


class OrderDetailResponse(OrderSummary):
    service_category_id: UUID | None = None
    level: str | None = None
    voucher_type: str | None = None
    notes: str | None = None
    cancelled_reason: str | None = None
    cancelled_at: str | None = None
    substance_id: UUID | None = None
    substance_name: str | None = None
    frequency: str | None = None
    appointments: list[AppointmentResponse] = []
    status_history: list[dict] = []


class PaginatedOrders(BaseModel):
    items: list[OrderSummary]
    total: int
    page: int
    page_size: int


# ============================================================
# ENDPOINTS
# ============================================================


@router.get(
    "",
    response_model=PaginatedOrders,
    summary="Listar órdenes de servicio",
    description=(
        "Filtros: status, client_id, staff_id, order_number, patient_id, search "
        "(nombre de cliente o paciente), service_category_id, service_id, "
        "service_type_id, level, origin, date_from/date_to (sobre created_at). "
        "Cada item ya trae client_name/patient_name/service_name/service_type_name "
        "resueltos, para no requerir llamadas adicionales por fila."
    ),
    dependencies=[Depends(PermissionChecker("ordenes_servicio", "view"))],
)
async def list_orders(
    session: DbSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    client_id: UUID | None = Query(default=None),
    staff_id: UUID | None = Query(
        default=None, description="Filtra órdenes con al menos una cita asignada a este personal"
    ),
    order_number: int | None = Query(default=None, description="Búsqueda exacta por N° de orden"),
    patient_id: UUID | None = Query(default=None),
    search: str | None = Query(default=None, description="Búsqueda por nombre de cliente/paciente"),
    service_category_id: UUID | None = Query(default=None),
    service_id: UUID | None = Query(default=None),
    service_type_id: UUID | None = Query(default=None),
    level: str | None = Query(default=None, description="nivel_1|nivel_2|nivel_3"),
    origin: str | None = Query(default=None, description="app|web|backoffice"),
    date_from: date | None = Query(
        default=None, description="Sobre created_at, día calendario Lima"
    ),
    date_to: date | None = Query(
        default=None, description="Sobre created_at, día calendario Lima"
    ),
) -> PaginatedOrders:
    repo = SqlAlchemyOrderRepository(session)
    # Límites del día calendario en hora de Lima, convertidos a UTC para
    # comparar contra `created_at` (timestamptz) — no medianoche UTC directa.
    from_utc, _ = lima_day_bounds_utc(date_from) if date_from else (None, None)
    _, to_utc = lima_day_bounds_utc(date_to) if date_to else (None, None)
    orders, total = await repo.list_all(
        DEFAULT_ORG,
        status=status_filter,
        client_id=client_id,
        staff_id=staff_id,
        order_number=order_number,
        patient_id=patient_id,
        search=search,
        service_category_id=service_category_id,
        service_id=service_id,
        service_type_id=service_type_id,
        level=level,
        origin=origin,
        date_from=from_utc,
        date_to=to_utc,
        page=page,
        page_size=page_size,
    )
    names = await _resolve_order_names(session, orders)
    staff_names = await _resolve_staff_names(
        session, [a for o in orders for a in o.appointments]
    )
    return PaginatedOrders(
        items=[_to_summary(o, names, staff_names) for o in orders],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear orden de servicio (backoffice)",
    description=(
        "Pantalla puente: permite crear órdenes manualmente.\n"
        "La orden inicia en estado `pendiente`."
    ),
    dependencies=[Depends(PermissionChecker("ordenes_servicio", "create"))],
)
async def create_order(
    body: CreateOrderRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> OrderDetailResponse:
    repo = SqlAlchemyOrderRepository(session)
    total = await _compute_order_total(session, body.service_type_id)
    await _assert_substance_if_required(session, body.service_type_id, body.substance_id)

    order = ServiceOrder(
        organization_id=DEFAULT_ORG,
        client_id=body.client_id,
        patient_id=body.patient_id,
        service_category_id=body.service_category_id,
        service_id=body.service_id,
        service_type_id=body.service_type_id,
        level=body.level,
        total=total,
        voucher_type=body.voucher_type,
        address=body.address,
        address_reference=body.address_reference,
        latitude=body.latitude,
        longitude=body.longitude,
        origin="backoffice",
        notes=body.notes,
        substance_id=body.substance_id,
        frequency=body.frequency,
        created_by=admin_id,
    )
    saved = await repo.save(order, is_new=True)

    await repo.record_status_change(saved.id, None, OrderStatus.PENDIENTE, admin_id)

    return await _build_detail(repo, session, saved.id)


@router.get(
    "/{order_id}",
    response_model=OrderDetailResponse,
    summary="Ver orden de servicio",
    description="Retorna orden con citas e historial de estados.",
    dependencies=[Depends(PermissionChecker("ordenes_servicio", "view"))],
)
async def get_order(order_id: UUID, session: DbSession) -> OrderDetailResponse:
    repo = SqlAlchemyOrderRepository(session)
    return await _build_detail(repo, session, order_id)


@router.patch(
    "/{order_id}/status",
    response_model=OrderDetailResponse,
    summary="Cambiar estado de la orden",
    description=(
        "Valida la transición con la máquina de estados.\n\n"
        "**Transiciones permitidas:**\n"
        "- pendiente → asignado, pendiente_asignar_manualmente, cancelado, rechazado\n"
        "- pendiente_asignar_manualmente → asignado, cancelado\n"
        "- asignado → completado, cancelado\n"
        "- completado → (ninguna, estado final)\n"
        "- cancelado → (ninguna, estado final)\n"
        "- rechazado → (ninguna, estado final)"
    ),
    dependencies=[Depends(PermissionChecker("ordenes_servicio", "edit"))],
)
async def change_order_status(
    order_id: UUID,
    body: ChangeStatusRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> OrderDetailResponse:
    repo = SqlAlchemyOrderRepository(session)
    order = await repo.get_by_id(order_id)
    if order is None:
        raise EntityNotFoundError("ServiceOrder", str(order_id))

    previous = order.status
    new_status = OrderStatus(body.new_status)

    order.change_status(new_status, by=admin_id, reason=body.reason)
    await repo.save(order)

    await repo.record_status_change(order_id, previous, new_status, admin_id, body.reason)

    if new_status == OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE:
        admin_ids = [a for a in await _active_admin_ids(session) if a != admin_id]
        await notify_event(
            session,
            event_type="asignamiento_manual",
            title="Orden requiere asignación manual",
            message=f"La orden N.º {order.order_number} necesita que un admin asigne personal manualmente.",
            admin_ids=admin_ids,
            related_order_id=order_id,
        )

    return await _build_detail(repo, session, order_id)


@router.post(
    "/{order_id}/appointments",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Agregar cita a la orden",
    dependencies=[Depends(PermissionChecker("ordenes_servicio", "edit"))],
)
async def create_appointment(
    order_id: UUID,
    body: CreateAppointmentRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> AppointmentResponse:
    repo = SqlAlchemyOrderRepository(session)
    order = await repo.get_by_id(order_id)
    if order is None:
        raise EntityNotFoundError("ServiceOrder", str(order_id))

    appt = Appointment(
        order_id=order_id,
        staff_id=body.staff_id,
        service_type_id=body.service_type_id,
        scheduled_at=body.scheduled_at,
        price=body.price,
        status=AppointmentStatus.ASIGNADO if body.staff_id else AppointmentStatus.PENDIENTE,
    )
    saved = await repo.add_appointment(appt)
    await _sync_shift_for_appointment(session, saved, order.client_id)
    await _maybe_mark_assigned(repo, order_id, session, acting_admin_id=admin_id)
    await _maybe_notify_new_service(session, order, saved.staff_id, previous_staff_id=None)
    staff_names = await _resolve_staff_names(session, [saved])
    return _appt_response(saved, staff_names)


@appointments_router.patch(
    "/appointments/{appointment_id}",
    response_model=AppointmentResponse,
    summary="Actualizar cita (admin — override completo)",
    description=(
        "Endpoint de administración: permite check-in, check-out, asignar "
        "staff y calificar, todo en un solo PATCH — pensado para correcciones "
        "de backoffice, no para el flujo normal de la app móvil.\n\n"
        "La app móvil usa los endpoints scoped de `/me/*` en su lugar (cada "
        "uno con una sola responsabilidad y validación de ownership): "
        "`POST /me/appointments/{id}/check-in`, `POST .../check-out` "
        "(personal) y `PATCH /me/appointments/{id}/rate` (cliente).\n\n"
        "Reasignar personal (staff_id) da 422 si la cita o su orden ya están "
        "en un estado terminal (completado/cancelado/rechazado) — el trabajo "
        "ya realizado no debe alterar Planilla/historial. check_in/check_out/"
        "rating sí se pueden seguir editando después de completada (correcciones)."
    ),
    dependencies=[Depends(PermissionChecker("ordenes_servicio", "edit"))],
)
async def update_appointment(
    appointment_id: UUID,
    body: UpdateAppointmentRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> AppointmentResponse:
    repo = SqlAlchemyOrderRepository(session)

    current = await repo.get_appointment_by_id(appointment_id)
    if current is None:
        raise EntityNotFoundError("Appointment", str(appointment_id))

    wants_reassignment = body.staff_id is not None and body.staff_id != current.staff_id
    if wants_reassignment:
        current_order = await repo.get_by_id(current.order_id)
        order_terminal = current_order is not None and current_order.status in (
            _ORDER_TERMINAL_STATUSES
        )
        appt_terminal = current.status in _APPOINTMENT_TERMINAL_STATUSES
        if order_terminal or appt_terminal:
            blocking_status = current.status.value if appt_terminal else current_order.status.value  # type: ignore[union-attr]
            raise InvalidTransitionError(blocking_status, "reasignar personal")

    kwargs = {}
    if body.staff_id is not None:
        kwargs["staff_id"] = body.staff_id
    if body.status is not None:
        kwargs["status"] = body.status
    if body.check_in_at is not None:
        kwargs["check_in_at"] = body.check_in_at
    if body.check_out_at is not None:
        kwargs["check_out_at"] = body.check_out_at
    if body.rating is not None:
        kwargs["rating"] = body.rating
    if body.rating_comment is not None:
        kwargs["rating_comment"] = body.rating_comment

    saved = await repo.update_appointment(appointment_id, **kwargs)
    if saved is None:
        raise EntityNotFoundError("Appointment", str(appointment_id))

    order = await repo.get_by_id(saved.order_id)
    await _sync_shift_for_appointment(session, saved, order.client_id if order else None)
    await _maybe_mark_assigned(repo, saved.order_id, session, acting_admin_id=admin_id)
    await _maybe_complete_order(repo, saved.order_id, session)
    if order is not None:
        await _maybe_notify_new_service(
            session, order, saved.staff_id, previous_staff_id=current.staff_id
        )

    staff_names = await _resolve_staff_names(session, [saved])
    return _appt_response(saved, staff_names)


# ============================================================
# ME (cliente/personal autenticados — app móvil)
# ============================================================


class CreateMyOrderRequest(BaseModel):
    """Crear orden desde la app del cliente. Sin `total`: se calcula server-side
    a partir del precio del tipo de servicio — el cliente no puede manipularlo."""

    patient_id: UUID
    service_category_id: UUID | None = None
    service_id: UUID | None = None
    service_type_id: UUID | None = None
    level: str | None = Field(default=None, description="nivel_1|nivel_2|nivel_3")
    voucher_type: str | None = Field(default=None, description="boleta|factura")
    address: str
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    notes: str | None = None
    substance_id: UUID | None = Field(
        default=None,
        description="Requerido si el tipo de servicio elegido tiene requires_substance=true",
    )
    frequency: str | None = Field(default=None, description="Ej. 'cada 8 horas'")


class RateAppointmentRequest(BaseModel):
    rating: int = Field(ge=1, le=5)
    rating_comment: str | None = None


def _require_role(principal: CurrentPrincipal, role: str) -> None:
    if principal.role != role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ErrorCode.FORBIDDEN, "message": f"Solo disponible para {role}"},
        )


def _order_belongs_to(order: ServiceOrder, principal: CurrentPrincipal) -> bool:
    if principal.role == "client":
        return order.client_id == principal.id
    return any(a.staff_id == principal.id for a in order.appointments)


@me_router.post(
    "/me/orders",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear orden de servicio (cliente)",
    description=(
        "La orden inicia en `pendiente`, `origin=app` fijo por el backend, y el "
        "`total` se calcula server-side desde `service_type_id` (nunca se acepta "
        "del body). El `patient_id` debe pertenecer al cliente autenticado."
    ),
)
async def create_my_order(
    body: CreateMyOrderRequest, principal: CurrentPrincipal, session: DbSession
) -> OrderDetailResponse:
    _require_role(principal, "client")

    patient_repo = SqlAlchemyPatientRepository(session)
    patient = await patient_repo.get_by_id(body.patient_id)
    if patient is None or patient.client_id != principal.id:
        raise EntityNotFoundError("Patient", str(body.patient_id))

    total = await _compute_order_total(session, body.service_type_id)
    await _assert_substance_if_required(session, body.service_type_id, body.substance_id)

    repo = SqlAlchemyOrderRepository(session)
    order = ServiceOrder(
        organization_id=DEFAULT_ORG,
        client_id=principal.id,
        patient_id=body.patient_id,
        service_category_id=body.service_category_id,
        service_id=body.service_id,
        service_type_id=body.service_type_id,
        level=body.level,
        total=total,
        voucher_type=body.voucher_type,
        address=body.address,
        address_reference=body.address_reference,
        latitude=body.latitude,
        longitude=body.longitude,
        origin="app",
        notes=body.notes,
        substance_id=body.substance_id,
        frequency=body.frequency,
        created_by=None,
    )
    saved = await repo.save(order, is_new=True)
    # changed_by tiene FK a admins.id — un cliente no puede ir ahí, se deja
    # en None (a diferencia de cancelled_by, que sí acepta cualquier UUID).
    await repo.record_status_change(saved.id, None, OrderStatus.PENDIENTE, None)

    await notify_event(
        session,
        event_type="nueva_orden",
        title="Nueva orden creada",
        message=f"Un cliente creó la orden N.º {saved.order_number} — pendiente de asignar personal.",
        admin_ids=await _active_admin_ids(session),
        related_order_id=saved.id,
    )

    return await _build_detail(repo, session, saved.id)


@me_router.get(
    "/me/orders",
    response_model=PaginatedOrders,
    summary="Listar mis órdenes (cliente o personal)",
    description="Cliente: órdenes propias. Personal: órdenes con al menos una cita asignada.",
)
async def list_my_orders(
    principal: CurrentPrincipal,
    session: DbSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedOrders:
    repo = SqlAlchemyOrderRepository(session)
    owner_kwargs = (
        {"client_id": principal.id} if principal.role == "client" else {"staff_id": principal.id}
    )
    orders, total = await repo.list_all(DEFAULT_ORG, page=page, page_size=page_size, **owner_kwargs)
    names = await _resolve_order_names(session, orders)
    staff_names = await _resolve_staff_names(session, [a for o in orders for a in o.appointments])
    return PaginatedOrders(
        items=[_to_summary(o, names, staff_names) for o in orders],
        total=total,
        page=page,
        page_size=page_size,
    )


@me_router.get(
    "/me/orders/{order_id}",
    response_model=OrderDetailResponse,
    summary="Ver mi orden (cliente o personal)",
)
async def get_my_order(
    order_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> OrderDetailResponse:
    repo = SqlAlchemyOrderRepository(session)
    order = await repo.get_by_id(order_id)
    if order is None or not _order_belongs_to(order, principal):
        raise EntityNotFoundError("ServiceOrder", str(order_id))
    return await _build_detail(repo, session, order_id)


@me_router.post(
    "/me/orders/{order_id}/cancel",
    response_model=OrderDetailResponse,
    summary="Cancelar mi orden (cliente)",
    description="422 si la orden ya está en un estado terminal (no se puede cancelar dos veces).",
)
async def cancel_my_order(
    order_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> OrderDetailResponse:
    _require_role(principal, "client")
    repo = SqlAlchemyOrderRepository(session)
    order = await repo.get_by_id(order_id)
    if order is None or order.client_id != principal.id:
        raise EntityNotFoundError("ServiceOrder", str(order_id))

    previous = order.status
    # `by` alimenta cancelled_by y record_status_change alimenta changed_by —
    # ambas columnas tienen FK a admins.id en la BD real (aunque el ORM no lo
    # modele), así que para una cancelación de cliente van en None; quién
    # canceló ya queda registrado en el `reason`.
    order.change_status(
        OrderStatus.CANCELADO, by=None, reason=f"Cancelado por el cliente {principal.id}"
    )
    await repo.save(order)
    await repo.record_status_change(
        order_id, previous, OrderStatus.CANCELADO, None, f"Cancelado por el cliente {principal.id}"
    )

    # Notifica al personal ya asignado (si lo hay) — el cliente que canceló
    # no necesita avisarse a sí mismo. Si la orden todavía no tenía personal
    # asignado, `staff_ids` queda vacío y `notify_event` es un no-op — no
    # hay a quién avisar, y eso es válido, no un error.
    assigned_staff_ids = {
        a.staff_id for a in order.appointments
        if a.staff_id is not None and a.status != AppointmentStatus.CANCELADO
    }
    client_name = await _client_display_name(session, order.client_id)
    await notify_event(
        session,
        event_type="cancelacion_orden",
        title="Cita cancelada",
        message=f"{client_name} canceló la orden N.º {order.order_number}.",
        staff_ids=list(assigned_staff_ids),
        admin_ids=await _active_admin_ids(session),
        related_order_id=order_id,
    )

    return await _build_detail(repo, session, order_id)


@me_router.patch(
    "/me/appointments/{appointment_id}/rate",
    response_model=AppointmentResponse,
    summary="Calificar una cita (cliente)",
    description="Solo el cliente dueño de la orden puede calificar sus propias citas.",
)
async def rate_my_appointment(
    appointment_id: UUID,
    body: RateAppointmentRequest,
    principal: CurrentPrincipal,
    session: DbSession,
) -> AppointmentResponse:
    _require_role(principal, "client")
    repo = SqlAlchemyOrderRepository(session)
    appt = await repo.get_appointment_by_id(appointment_id)
    if appt is None:
        raise EntityNotFoundError("Appointment", str(appointment_id))
    order = await repo.get_by_id(appt.order_id)
    if order is None or order.client_id != principal.id:
        raise EntityNotFoundError("Appointment", str(appointment_id))

    saved = await repo.update_appointment(
        appointment_id, rating=body.rating, rating_comment=body.rating_comment
    )
    staff_names = await _resolve_staff_names(session, [saved])
    return _appt_response(saved, staff_names)


class MyAppointmentResponse(BaseModel):
    """Cita propia de personal, con datos de la orden ya resueltos."""

    id: UUID
    order_id: UUID
    client_name: str | None = None
    patient_name: str | None = None
    address: str
    scheduled_at: str
    status: str
    check_in_at: str | None = None
    check_out_at: str | None = None
    rating: int | None = None
    rating_comment: str | None = None
    # Solo se resuelve si la orden tiene substance_id (tipo de servicio con
    # requires_substance=true) — mismo dato que ve el cliente/admin en
    # OrderDetailResponse, aquí también expuesto al personal asignado.
    substance_name: str | None = None
    frequency: str | None = None


@me_router.get(
    "/me/appointments",
    response_model=list[MyAppointmentResponse],
    summary="Mis citas (personal)",
)
async def list_my_appointments(
    principal: CurrentPrincipal,
    session: DbSession,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> list[MyAppointmentResponse]:
    _require_role(principal, "staff")

    from app.modules.service_orders.infrastructure.models import (
        AppointmentModel,
        ServiceOrderModel,
    )

    stmt = (
        select(AppointmentModel, ServiceOrderModel)
        .join(ServiceOrderModel, ServiceOrderModel.id == AppointmentModel.order_id)
        .where(AppointmentModel.staff_id == principal.id)
        .order_by(AppointmentModel.scheduled_at)
    )
    if date_from:
        from_utc, _ = lima_day_bounds_utc(date_from)
        stmt = stmt.where(AppointmentModel.scheduled_at >= from_utc)
    if date_to:
        _, to_utc = lima_day_bounds_utc(date_to)
        stmt = stmt.where(AppointmentModel.scheduled_at <= to_utc)

    result = await session.execute(stmt)
    rows = result.all()
    names = await _resolve_order_names(session, [order for _, order in rows])

    substance_ids = {order.substance_id for _, order in rows if order.substance_id}
    substance_names: dict[UUID, str] = {}
    if substance_ids:
        from app.modules.inventory.infrastructure.models import SubstanceModel

        sub_result = await session.execute(
            select(SubstanceModel.id, SubstanceModel.name).where(
                SubstanceModel.id.in_(substance_ids)
            )
        )
        substance_names = dict(sub_result.all())

    return [
        MyAppointmentResponse(
            id=appt.id,
            order_id=appt.order_id,
            client_name=names["clients"].get(order.client_id),
            patient_name=names["patients"].get(order.patient_id),
            address=order.address,
            scheduled_at=appt.scheduled_at.isoformat() if appt.scheduled_at else "",
            status=appt.status,
            check_in_at=appt.check_in_at.isoformat() if appt.check_in_at else None,
            check_out_at=appt.check_out_at.isoformat() if appt.check_out_at else None,
            rating=appt.rating,
            rating_comment=appt.rating_comment,
            substance_name=(
                substance_names.get(order.substance_id) if order.substance_id else None
            ),
            frequency=order.frequency,
        )
        for appt, order in rows
    ]


async def _my_appointment_response(
    repo: SqlAlchemyOrderRepository, session: DbSession, appt: Appointment
) -> MyAppointmentResponse:
    order = await repo.get_by_id(appt.order_id)
    names = (
        await _resolve_order_names(session, [order])
        if order
        else {"clients": {}, "patients": {}}
    )
    substance_name = None
    if order and order.substance_id:
        from app.modules.inventory.infrastructure.models import SubstanceModel

        result = await session.execute(
            select(SubstanceModel.name).where(SubstanceModel.id == order.substance_id)
        )
        substance_name = result.scalar_one_or_none()

    return MyAppointmentResponse(
        id=appt.id,
        order_id=appt.order_id,
        client_name=names["clients"].get(order.client_id) if order else None,
        patient_name=names["patients"].get(order.patient_id) if order else None,
        address=order.address if order else "",
        scheduled_at=appt.scheduled_at.isoformat() if appt.scheduled_at else "",
        status=appt.status.value,
        check_in_at=appt.check_in_at.isoformat() if appt.check_in_at else None,
        check_out_at=appt.check_out_at.isoformat() if appt.check_out_at else None,
        rating=appt.rating,
        rating_comment=appt.rating_comment,
        substance_name=substance_name,
        frequency=order.frequency if order else None,
    )


@me_router.get(
    "/me/appointments/{appointment_id}",
    response_model=MyAppointmentResponse,
    summary="Ver mi cita (personal)",
)
async def get_my_appointment(
    appointment_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> MyAppointmentResponse:
    _require_role(principal, "staff")
    repo = SqlAlchemyOrderRepository(session)
    appt = await repo.get_appointment_by_id(appointment_id)
    if appt is None or appt.staff_id != principal.id:
        raise EntityNotFoundError("Appointment", str(appointment_id))
    return await _my_appointment_response(repo, session, appt)


@me_router.post(
    "/me/appointments/{appointment_id}/check-in",
    response_model=MyAppointmentResponse,
    summary="Marcar check-in (personal)",
    description="Timestamp del servidor — el cliente no puede enviar su propia hora.",
)
async def check_in_my_appointment(
    appointment_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> MyAppointmentResponse:
    _require_role(principal, "staff")
    repo = SqlAlchemyOrderRepository(session)
    current = await repo.get_appointment_by_id(appointment_id)
    if current is None or current.staff_id != principal.id:
        raise EntityNotFoundError("Appointment", str(appointment_id))
    if current.check_in_at is not None:
        raise ValidationError("Ya se registró el check-in de esta cita")

    now = datetime.now(UTC)
    earliest = current.scheduled_at - timedelta(minutes=30)
    if now < earliest:
        local_time = to_lima(current.scheduled_at).strftime("%d/%m/%Y %I:%M %p")
        raise ValidationError(
            f"Todavía no puedes registrar la llegada — esta cita está programada "
            f"para el {local_time} (hora Lima). Puedes hacer check-in desde 30 "
            "minutos antes de la hora acordada."
        )

    saved = await repo.update_appointment(
        appointment_id,
        check_in_at=now,
        status=AppointmentStatus.EN_PROGRESO.value,
    )
    order = await repo.get_by_id(saved.order_id)
    if order is not None:
        staff_name = await _staff_display_name(session, principal.id)
        await notify_event(
            session,
            event_type="inicio_jornada",
            title="Tu personal ha llegado",
            message=f"{staff_name} inició la atención de tu orden N.º {order.order_number}.",
            client_ids=[order.client_id],
            admin_ids=await _active_admin_ids(session),
            related_order_id=order.id,
        )
    return await _my_appointment_response(repo, session, saved)


@me_router.post(
    "/me/appointments/{appointment_id}/check-out",
    response_model=MyAppointmentResponse,
    summary="Marcar check-out (personal)",
    description="Timestamp del servidor. Requiere check-in previo.",
)
async def check_out_my_appointment(
    appointment_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> MyAppointmentResponse:
    _require_role(principal, "staff")
    repo = SqlAlchemyOrderRepository(session)
    current = await repo.get_appointment_by_id(appointment_id)
    if current is None or current.staff_id != principal.id:
        raise EntityNotFoundError("Appointment", str(appointment_id))
    if current.check_in_at is None:
        raise ValidationError("Debe registrar el check-in antes del check-out")
    if current.check_out_at is not None:
        raise ValidationError("Ya se registró el check-out de esta cita")

    saved = await repo.update_appointment(
        appointment_id,
        check_out_at=datetime.now(UTC),
        status=AppointmentStatus.COMPLETADO.value,
    )
    order = await repo.get_by_id(saved.order_id)
    await _sync_shift_for_appointment(session, saved, order.client_id if order else None)
    await _maybe_complete_order(repo, saved.order_id, session)
    if order is not None:
        await _maybe_deduct_substance_stock(session, order, saved.id)
        staff_name = await _staff_display_name(session, principal.id)
        await notify_event(
            session,
            event_type="termino_jornada",
            title="Tu servicio ha finalizado",
            message=f"{staff_name} finalizó la atención de tu orden N.º {order.order_number}.",
            client_ids=[order.client_id],
            admin_ids=await _active_admin_ids(session),
            related_order_id=order.id,
        )
    return await _my_appointment_response(repo, session, saved)


@me_router.post(
    "/me/appointments/{appointment_id}/cancel",
    response_model=MyAppointmentResponse,
    summary="Cancelar mi cita (personal)",
    description=(
        "El personal cancela su propia cita asignada — antes no existía ningún "
        "endpoint para esto (solo check-in/check-out). 422 si la cita ya está "
        "en un estado final (`completado`/`cancelado`). Si era la única cita "
        "activa de la orden, la orden vuelve a `pendiente_asignar_manualmente` "
        "para que un admin reasigne (dispara `asignamiento_manual`); si la "
        "orden tenía otras citas activas, no cambia de estado."
    ),
)
async def cancel_my_appointment(
    appointment_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> MyAppointmentResponse:
    _require_role(principal, "staff")
    repo = SqlAlchemyOrderRepository(session)
    current = await repo.get_appointment_by_id(appointment_id)
    if current is None or current.staff_id != principal.id:
        raise EntityNotFoundError("Appointment", str(appointment_id))
    if current.status in (AppointmentStatus.CANCELADO, AppointmentStatus.COMPLETADO):
        raise ValidationError("Esta cita ya está en un estado final, no se puede cancelar")

    saved = await repo.update_appointment(appointment_id, status=AppointmentStatus.CANCELADO.value)
    await _sync_shift_for_appointment(session, saved, None)

    order = await repo.get_by_id(saved.order_id)
    if order is not None:
        staff_name = await _staff_display_name(session, principal.id)
        remaining_active = [
            a
            for a in order.appointments
            if a.id != saved.id and a.status != AppointmentStatus.CANCELADO
        ]
        if not remaining_active and order.status == OrderStatus.ASIGNADO:
            previous = order.status
            order.change_status(OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE)
            await repo.save(order)
            await repo.record_status_change(
                order.id,
                previous,
                OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE,
                None,
                f"{staff_name} canceló su cita — requiere reasignación",
            )
            await notify_event(
                session,
                event_type="asignamiento_manual",
                title="Orden requiere asignación manual",
                message=(
                    f"{staff_name} canceló su cita de la orden N.º {order.order_number} "
                    "— necesita reasignación."
                ),
                admin_ids=await _active_admin_ids(session),
                related_order_id=order.id,
            )
        await notify_event(
            session,
            event_type="cancelacion_cita_personal",
            title="Tu personal canceló la cita",
            message=f"{staff_name} canceló la cita de tu orden N.º {order.order_number}.",
            client_ids=[order.client_id],
            related_order_id=order.id,
        )

    return await _my_appointment_response(repo, session, saved)


# ============================================================
# HELPERS
# ============================================================


async def _compute_order_total(session: DbSession, service_type_id: UUID | None) -> float:
    """Total real de una orden: siempre el precio del tipo de servicio en el
    catálogo, nunca lo que venga en el body (bug de auditoría — antes se
    confiaba en `CreateOrderRequest.total`, permitiendo manipular el precio)."""
    if not service_type_id:
        return 0.0
    result = await session.execute(
        select(ServiceTypeModel.price).where(ServiceTypeModel.id == service_type_id)
    )
    price = result.scalar_one_or_none()
    return float(price) if price is not None else 0.0


async def _assert_substance_if_required(
    session: DbSession, service_type_id: UUID | None, substance_id: UUID | None
) -> None:
    """Si el tipo de servicio elegido tiene `requires_substance=true` (ej.
    inyectables), la orden debe indicar cuál sustancia se va a administrar —
    dato que la app legacy (`icn-app-nurses`) mostraba de solo lectura en el
    detalle de la cita, pero que en el sistema nuevo nunca se llegó a
    capturar en ningún punto (ni al crear la orden, ni en ningún otro lado)."""
    if not service_type_id:
        return
    result = await session.execute(
        select(ServiceTypeModel.requires_substance).where(ServiceTypeModel.id == service_type_id)
    )
    requires_substance = result.scalar_one_or_none()
    if requires_substance and substance_id is None:
        raise ValidationError(
            "Este tipo de servicio requiere indicar qué sustancia se administrará "
            "(substance_id)."
        )


async def _resolve_order_names(
    session: DbSession, orders: list[ServiceOrder]
) -> dict[str, dict[UUID, str]]:
    """Batch-resuelve client/patient/service/service_type names para evitar N+1."""
    client_ids = {o.client_id for o in orders}
    patient_ids = {o.patient_id for o in orders}
    service_ids = {o.service_id for o in orders if o.service_id}
    service_type_ids = {o.service_type_id for o in orders if o.service_type_id}

    clients: dict[UUID, str] = {}
    if client_ids:
        result = await session.execute(select(ClientModel).where(ClientModel.id.in_(client_ids)))
        for c in result.scalars():
            clients[c.id] = (
                c.business_name
                if c.client_type == "empresa"
                else f"{c.first_name or ''} {c.last_name or ''}".strip()
            )

    patients: dict[UUID, str] = {}
    if patient_ids:
        result = await session.execute(
            select(PatientModel).where(PatientModel.id.in_(patient_ids))
        )
        for p in result.scalars():
            patients[p.id] = f"{p.first_name} {p.last_name}"

    services: dict[UUID, str] = {}
    if service_ids:
        result = await session.execute(select(ServiceModel).where(ServiceModel.id.in_(service_ids)))
        for s in result.scalars():
            services[s.id] = s.name

    service_types: dict[UUID, str] = {}
    if service_type_ids:
        result = await session.execute(
            select(ServiceTypeModel).where(ServiceTypeModel.id.in_(service_type_ids))
        )
        for st in result.scalars():
            service_types[st.id] = st.name

    return {
        "clients": clients,
        "patients": patients,
        "services": services,
        "service_types": service_types,
    }


class _StaffInfo(NamedTuple):
    name: str
    photo_url: str | None


async def _resolve_staff_names(
    session: DbSession, appointments: list[Appointment]
) -> dict[UUID, _StaffInfo]:
    staff_ids = {a.staff_id for a in appointments if a.staff_id}
    if not staff_ids:
        return {}
    result = await session.execute(select(StaffModel).where(StaffModel.id.in_(staff_ids)))
    return {s.id: _StaffInfo(f"{s.first_name} {s.last_name}", s.photo_url) for s in result.scalars()}


def _shift_bucket(scheduled_at: datetime) -> ShiftType:
    """Mapea la hora de una cita a un turno (mismos rangos que Personal → Jornadas).

    Se convierte a hora de Lima antes de derivar el turno — bug de auditoría:
    antes se usaba `.time()` directo sobre un datetime en UTC, corriendo el
    turno (y el día) cerca de la medianoche Lima (UTC-5)."""
    t = to_lima(scheduled_at).time()
    if time(8, 0) <= t < time(14, 0):
        return ShiftType.MANANA
    if time(14, 0) <= t < time(20, 0):
        return ShiftType.TARDE
    return ShiftType.NOCHE


_SHIFT_LABELS: dict[ShiftType, str] = {
    ShiftType.MANANA: "mañana",
    ShiftType.TARDE: "tarde",
    ShiftType.NOCHE: "noche",
    ShiftType.MANANA_TARDE: "mañana y tarde",
    ShiftType.MANANA_TARDE_NOCHE: "mañana, tarde y noche",
    ShiftType.TARDE_NOCHE: "tarde y noche",
    ShiftType.NOCHE_MANANA: "noche y mañana",
    ShiftType.NO_DISPONIBLE: "no disponible",
}


async def _assert_no_shift_conflict(
    session: DbSession,
    staff_id: UUID,
    shift_date: date,
    shift: ShiftType,
    appointment_id: UUID,
) -> None:
    """
    `staff_shifts` tiene `UNIQUE(staff_id, date, shift)` — una Jornada por
    turno por colaborador por día. Si ya existe una Jornada para ese turno
    ligada a OTRA cita, `sync_from_appointment` reventaría con
    `IntegrityError` al intentar insertar una segunda fila para la misma
    combinación — y ese error caía en el handler genérico de `IntegrityError`
    (`app/api/main.py`), que **siempre** responde "email o documento" sin
    importar cuál constraint falló en realidad (mismo bug de auditoría
    documentado en Parte 3, causa distinta).

    Se valida ANTES de tocar la BD para dar un 409 con mensaje específico y
    accionable, en vez de dejar que el INSERT choque y el usuario reciba un
    mensaje que no tiene nada que ver con lo que pasó. No es un bug de datos:
    es una regla de negocio real (un colaborador no puede atender dos citas
    en el mismo turno el mismo día) que antes fallaba con el mensaje
    equivocado en vez de bloquear con uno claro.
    """
    stmt = select(StaffShiftModel.appointment_id).where(
        and_(
            StaffShiftModel.staff_id == staff_id,
            StaffShiftModel.date == shift_date,
            StaffShiftModel.shift == shift.value,
        )
    )
    existing_appointment_id = (await session.execute(stmt)).scalar_one_or_none()
    if existing_appointment_id is not None and existing_appointment_id != appointment_id:
        raise ValidationError(
            f"Este colaborador ya tiene otra cita asignada en el turno "
            f"'{_SHIFT_LABELS[shift]}' del {shift_date.isoformat()} — no puede "
            f"atender dos citas en el mismo turno. Elige otro horario o colaborador."
        )


async def _sync_shift_for_appointment(
    session: DbSession, appt: Appointment, client_id: UUID | None
) -> None:
    """
    Mantiene sincronizada la Jornada (Personal → Jornadas / Reportes / Planilla)
    con el personal asignado a esta cita. Se identifica por appointment_id, así
    que reasignar o cancelar la cita mueve/borra la jornada correcta sin tocar
    jornadas creadas manualmente desde el backoffice.
    """
    shift_repo = SqlAlchemyShiftRepository(session)
    if appt.staff_id is None or appt.status == AppointmentStatus.CANCELADO:
        await shift_repo.delete_by_appointment(appt.id)  # type: ignore[arg-type]
        return

    shift_date = to_lima(appt.scheduled_at).date()
    shift = _shift_bucket(appt.scheduled_at)
    await _assert_no_shift_conflict(session, appt.staff_id, shift_date, shift, appt.id)  # type: ignore[arg-type]

    await shift_repo.sync_from_appointment(
        appt.id,  # type: ignore[arg-type]
        staff_id=appt.staff_id,
        client_id=client_id,
        # Día calendario en Lima, no UTC — misma razón que _shift_bucket.
        shift_date=shift_date,
        shift=shift,
    )


_ORDER_ASSIGNABLE_STATUSES = {OrderStatus.PENDIENTE, OrderStatus.PENDIENTE_ASIGNAR_MANUALMENTE}


async def _maybe_deduct_substance_stock(
    session: DbSession, order: ServiceOrder, appointment_id: UUID
) -> None:
    """Si la orden tenía `substance_id` (tipo de servicio con
    `requires_substance=true`), descuenta 1 unidad de stock al completar la
    cita — un movimiento de inventario ligado a `appointment_id` (columna que
    ya existía en la BD pero nunca se usaba desde ningún endpoint). Cantidad
    fija de 1 unidad por cita completada — no hay forma hoy de indicar una
    cantidad distinta por administración, es una simplificación deliberada."""
    if order.substance_id is None:
        return
    from app.modules.inventory.infrastructure.models import (
        InventoryMovementModel,
        SubstanceModel,
    )

    await session.execute(
        update(SubstanceModel)
        .where(SubstanceModel.id == order.substance_id)
        .values(stock_quantity=SubstanceModel.stock_quantity - 1)
    )
    session.add(
        InventoryMovementModel(
            organization_id=order.organization_id,
            substance_id=order.substance_id,
            quantity=-1,
            movement_type="salida",
            reason=f"Descontado automáticamente al completar la orden N.º {order.order_number}",
            appointment_id=appointment_id,
            created_by=None,
        )
    )
    await session.flush()


async def _client_display_name(session: DbSession, client_id: UUID) -> str:
    client = await session.get(ClientModel, client_id)
    if client is None:
        return "Un cliente"
    return (
        client.business_name
        if client.client_type == "empresa"
        else f"{client.first_name or ''} {client.last_name or ''}".strip()
    ) or "Un cliente"


async def _staff_display_name(session: DbSession, staff_id: UUID) -> str:
    staff = await session.get(StaffModel, staff_id)
    if staff is None:
        return "El personal"
    return f"{staff.first_name} {staff.last_name}".strip() or "El personal"


async def _admin_display_name(session: DbSession, admin_id: UUID) -> str:
    admin = await session.get(AdminModel, admin_id)
    if admin is None:
        return "Un admin"
    return f"{admin.first_name} {admin.last_name}".strip() or "Un admin"


async def _active_admin_ids(session: DbSession) -> list[UUID]:
    """IDs de admins activos — destinatarios de las notificaciones de sistema
    que le interesan al backoffice (campanita), además de cliente/personal."""
    result = await session.execute(
        select(AdminModel.id).where(AdminModel.is_active.is_(True), AdminModel.deleted_at.is_(None))
    )
    return list(result.scalars().all())


async def _maybe_notify_new_service(
    session: DbSession, order: ServiceOrder, staff_id: UUID | None, previous_staff_id: UUID | None
) -> None:
    """`nuevo_servicio` — contraparte de `servicio_aprobado` pero para el
    **personal**: avisa al colaborador cuando se le asigna una cita nueva
    (equivalente al legacy "Han solicitado tu servicio", Módulo 10 de
    `documentacion.MD`). Antes de esto, el personal nunca se enteraba de una
    asignación salvo entrando a la app a revisar. Solo dispara si `staff_id`
    es nuevo (asignación real) — reasignar al mismo colaborador (no-op) o
    quitarle la cita no cuenta."""
    if staff_id is None or staff_id == previous_staff_id:
        return
    await notify_event(
        session,
        event_type="nuevo_servicio",
        title="Nuevo servicio asignado",
        message=f"Te asignaron una nueva atención — orden N.º {order.order_number}.",
        staff_ids=[staff_id],
        related_order_id=order.id,
    )


async def _maybe_mark_assigned(
    repo: SqlAlchemyOrderRepository,
    order_id: UUID,
    session: DbSession,
    acting_admin_id: UUID | None = None,
) -> None:
    """
    Sincroniza `service_orders.status` → `asignado` en cuanto la orden tiene
    al menos una cita con personal asignado (staff_id) — es la otra mitad de
    `_maybe_complete_order`: sin este paso, una orden creada por un cliente
    (`pendiente`) nunca avanzaba de estado sola al asignarle personal desde
    `POST /orders/{id}/appointments`, así que el auto-sync a `completado`
    nunca se disparaba en el flujo real (solo si alguien hacía el
    `PATCH /orders/{id}/status` manual primero).

    Solo actúa si la orden está en `pendiente`/`pendiente_asignar_manualmente`
    (únicos orígenes permitidos hacia `asignado` en la máquina de estados) y
    tiene al menos una cita con `staff_id` no cancelada.

    Notifica al cliente (`event_type="servicio_aprobado"`) que ya tiene
    personal asignado, y a los demás admins activos (para la campanita) —
    `acting_admin_id` se excluye de esa lista: el admin que hizo la
    asignación no necesita que se le avise de su propia acción.
    """
    order = await repo.get_by_id(order_id)
    if order is None or order.status not in _ORDER_ASSIGNABLE_STATUSES:
        return

    has_assigned_appointment = any(
        a.staff_id is not None and a.status != AppointmentStatus.CANCELADO
        for a in order.appointments
    )
    if not has_assigned_appointment:
        return

    previous = order.status
    order.change_status(OrderStatus.ASIGNADO)
    await repo.save(order)
    await repo.record_status_change(
        order_id,
        previous,
        OrderStatus.ASIGNADO,
        None,
        "Personal asignado automáticamente a la primera cita de la orden",
    )
    admin_ids = [a for a in await _active_admin_ids(session) if a != acting_admin_id]
    message = f"Tu orden N.º {order.order_number} ya tiene personal asignado para atenderte."
    if acting_admin_id is not None:
        admin_name = await _admin_display_name(session, acting_admin_id)
        message += f" (asignado por {admin_name})"
    await notify_event(
        session,
        event_type="servicio_aprobado",
        title="Ya tienes personal asignado",
        message=message,
        client_ids=[order.client_id],
        admin_ids=admin_ids,
        related_order_id=order_id,
    )


async def _maybe_complete_order(repo: SqlAlchemyOrderRepository, order_id: UUID, session: DbSession) -> None:
    """
    Sincroniza `service_orders.status` → `completado` cuando la última cita no
    cancelada de la orden termina su check-out — mismo espíritu que
    `_sync_shift_for_appointment` para Jornadas, pero para el status de la
    orden (antes solo se podía completar manualmente vía
    `PATCH /orders/{id}/status`).

    Solo actúa si la orden está en `asignado` (única transición permitida a
    `completado` por la máquina de estados) y tiene al menos una cita no
    cancelada — evita "completar" una orden sin ningún servicio real, y
    respeta que `completado`/`cancelado` son estados finales.

    Dispara `event_type="servicio_finalizado"` al cliente — distinto de
    `termino_jornada` (que avisa por cada cita/check-out individual): este
    es el evento de "toda la orden ya terminó", solo se dispara una vez.
    """
    order = await repo.get_by_id(order_id)
    if order is None or order.status != OrderStatus.ASIGNADO:
        return

    active_appointments = [a for a in order.appointments if a.status != AppointmentStatus.CANCELADO]
    if not active_appointments:
        return
    if any(a.status != AppointmentStatus.COMPLETADO for a in active_appointments):
        return

    previous = order.status
    order.change_status(OrderStatus.COMPLETADO)
    await repo.save(order)
    await repo.record_status_change(
        order_id,
        previous,
        OrderStatus.COMPLETADO,
        None,
        "Completado automáticamente al finalizar la última cita",
    )
    await notify_event(
        session,
        event_type="servicio_finalizado",
        title="Orden completada",
        message=f"Tu orden N.º {order.order_number} se completó exitosamente.",
        client_ids=[order.client_id],
        related_order_id=order_id,
    )


async def _build_detail(
    repo: SqlAlchemyOrderRepository, session: DbSession, order_id: UUID
) -> OrderDetailResponse:
    order = await repo.get_by_id(order_id)
    if order is None:
        raise EntityNotFoundError("ServiceOrder", str(order_id))
    history = await repo.get_status_history(order_id)
    names = await _resolve_order_names(session, [order])
    staff_names = await _resolve_staff_names(session, order.appointments)

    substance_name = None
    if order.substance_id:
        from app.modules.inventory.infrastructure.models import SubstanceModel

        result = await session.execute(
            select(SubstanceModel.name).where(SubstanceModel.id == order.substance_id)
        )
        substance_name = result.scalar_one_or_none()

    return OrderDetailResponse(
        id=order.id,
        order_number=order.order_number,
        client_id=order.client_id,
        client_name=names["clients"].get(order.client_id),
        patient_id=order.patient_id,
        patient_name=names["patients"].get(order.patient_id),
        service_id=order.service_id,
        service_name=names["services"].get(order.service_id) if order.service_id else None,
        service_type_id=order.service_type_id,
        service_type_name=(
            names["service_types"].get(order.service_type_id) if order.service_type_id else None
        ),
        assigned_staff_names=_compute_assigned_staff_names(order, staff_names),
        status=order.status.value,
        total=order.total,
        origin=order.origin,
        created_at=order.created_at.isoformat(),
        service_category_id=order.service_category_id,
        level=order.level,
        voucher_type=order.voucher_type,
        address=order.address,
        address_reference=order.address_reference,
        latitude=order.latitude,
        longitude=order.longitude,
        notes=order.notes,
        cancelled_reason=order.cancelled_reason,
        cancelled_at=order.cancelled_at.isoformat() if order.cancelled_at else None,
        substance_id=order.substance_id,
        substance_name=substance_name,
        frequency=order.frequency,
        appointments=[_appt_response(a, staff_names) for a in order.appointments],
        status_history=history,
    )


def _compute_assigned_staff_names(
    order: ServiceOrder, staff_names: dict[UUID, _StaffInfo]
) -> list[str]:
    """Nombres del personal con cita **no cancelada** en esta orden, sin
    duplicar. Compartido entre `_to_summary()` (listado) y `_build_detail()`
    (detalle) — antes solo lo calculaba el listado; el detalle construía
    `OrderDetailResponse` directo sin pasarlo, cayendo siempre en el default
    `[]` del schema (bug encontrado 2026-07-14: una cita completada con
    staff_id seguía mostrando `assigned_staff_names: []`)."""
    seen: dict[str, None] = {}
    for appt in order.appointments:
        if appt.staff_id and appt.status != AppointmentStatus.CANCELADO:
            info = staff_names.get(appt.staff_id)
            if info:
                seen[info.name] = None
    return list(seen.keys())


def _to_summary(
    order: ServiceOrder,
    names: dict[str, dict[UUID, str]],
    staff_names: dict[UUID, _StaffInfo] | None = None,
) -> OrderSummary:
    staff_names = staff_names or {}

    # Próxima cita: la futura no cancelada más cercana; si todas ya pasaron,
    # la más reciente pasada; `None` si no hay ninguna cita no cancelada.
    # `order.appointments` ya viene precargado (relationship lazy="selectin"),
    # sin queries adicionales por fila.
    active_appts = [a for a in order.appointments if a.status != AppointmentStatus.CANCELADO]
    next_appointment_at = None
    if active_appts:
        now = datetime.now(UTC)
        future = [a for a in active_appts if a.scheduled_at >= now]
        chosen = min(future, key=lambda a: a.scheduled_at) if future else max(
            active_appts, key=lambda a: a.scheduled_at
        )
        next_appointment_at = chosen.scheduled_at.isoformat()

    return OrderSummary(
        id=order.id,
        order_number=order.order_number,
        client_id=order.client_id,
        client_name=names["clients"].get(order.client_id),
        patient_id=order.patient_id,
        patient_name=names["patients"].get(order.patient_id),
        service_id=order.service_id,
        service_name=names["services"].get(order.service_id) if order.service_id else None,
        service_type_id=order.service_type_id,
        service_type_name=(
            names["service_types"].get(order.service_type_id) if order.service_type_id else None
        ),
        assigned_staff_names=_compute_assigned_staff_names(order, staff_names),
        next_appointment_at=next_appointment_at,
        address=order.address,
        address_reference=order.address_reference,
        latitude=order.latitude,
        longitude=order.longitude,
        status=order.status.value,
        total=order.total,
        origin=order.origin,
        created_at=order.created_at.isoformat(),
    )


def _appt_response(
    a: Appointment, staff_names: dict[UUID, _StaffInfo] | None = None
) -> AppointmentResponse:
    staff_names = staff_names or {}
    info = staff_names.get(a.staff_id) if a.staff_id else None
    return AppointmentResponse(
        id=a.id,
        order_id=a.order_id,
        staff_id=a.staff_id,
        staff_name=info.name if info else None,
        staff_photo_url=info.photo_url if info else None,
        service_type_id=a.service_type_id,
        scheduled_at=a.scheduled_at.isoformat() if a.scheduled_at else "",
        price=a.price,
        status=a.status.value,
        check_in_at=a.check_in_at.isoformat() if a.check_in_at else None,
        check_out_at=a.check_out_at.isoformat() if a.check_out_at else None,
        rating=a.rating,
        rating_comment=a.rating_comment,
    )
