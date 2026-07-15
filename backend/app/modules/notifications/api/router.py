"""
Notifications Module — API Router.

Endpoints:
  GET    /api/v1/notifications                → Listar notificaciones (filtros)
  POST   /api/v1/notifications                → Crear notificación manual (broadcast)
  GET    /api/v1/notifications/{id}/recipients → Ver destinatarios
  PATCH  /api/v1/notifications/read/{id}      → Marcar como leída (admin, requiere permiso)
  GET    /api/v1/me/notifications              → Mis notificaciones (app móvil)
  PATCH  /api/v1/me/notifications/read/{id}    → Marcar como leída (app móvil, ownership)
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, or_, select

from app.api.dependencies import CurrentAdminId, CurrentPrincipal, DbSession, PermissionChecker
from app.infrastructure.push.firebase_push import send_push
from app.modules.notifications.infrastructure.models import (
    NotificationModel,
    NotificationRecipientModel,
)
from app.shared.domain.exceptions import EntityNotFoundError, ValidationError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/notifications", tags=["Notificaciones"])

# Sin prefijo — ruta `/me/notifications` literal (convención del proyecto, ver
# app/modules/mobile_auth/api/router.py). Registrado aparte en v1/router.py.
me_router = APIRouter(tags=["Notificaciones"])

# Los valores de cada enum de Postgres no se solapan: comparar una columna
# tipada contra un string ajeno a su enum (ej. event_type == "clientes") hace
# que asyncpg falle el cast con 500 en vez de simplemente no matchear.
# Se valida en Python antes de armar el WHERE para evitarlo.
EVENT_TYPES = {
    "nueva_orden",
    "cancelacion_orden",
    "servicio_aprobado",
    "servicio_finalizado",
    "asignamiento_manual",
    "inicio_jornada",
    "termino_jornada",
    "nuevo_servicio",
    "recordatorio_cliente",
    "recordatorio_personal",
    "personal_no_disponible",
    "nuevo_contacto",
    "cancelacion_cita_personal",
    "nuevo_comentario_blog",
}
AUDIENCES = {"clientes", "personal", "todos"}

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


# ============================================================
# SCHEMAS
# ============================================================


class CreateNotificationRequest(BaseModel):
    """Crear notificación manual (broadcast por audiencia)."""

    title: str = Field(max_length=255)
    message: str
    audience: str = Field(description="clientes | personal | todos")


class NotificationResponse(BaseModel):
    id: UUID
    title: str
    message: str
    origin: str
    audience: str | None = None
    event_type: str | None = None
    type: str = Field(
        description=(
            "Campo 'Tipo' unificado del listado legacy: event_type si es del "
            "sistema, o audience si fue creada manualmente (clientes/personal/todos)."
        )
    )
    related_order_id: UUID | None = None
    created_at: str
    recipients_count: int = 0


class RecipientResponse(BaseModel):
    id: UUID
    staff_id: UUID | None = None
    client_id: UUID | None = None
    is_read: bool
    read_at: str | None = None
    push_sent: bool


class PaginatedNotifications(BaseModel):
    items: list[NotificationResponse]
    total: int
    page: int
    page_size: int


# ============================================================
# ENDPOINTS
# ============================================================


@router.get(
    "",
    response_model=PaginatedNotifications,
    summary="Listar notificaciones",
    description=(
        "Filtros: origen, tipo de evento, audiencia, y `type` (unificado: "
        "matchea contra event_type O audience, igual al filtro 'Tipo' del sistema legacy)."
    ),
    dependencies=[Depends(PermissionChecker("notificaciones", "view"))],
)
async def list_notifications(
    session: DbSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    origin: str | None = Query(default=None, description="sistema | web"),
    event_type: str | None = Query(default=None),
    audience: str | None = Query(default=None),
    type_filter: str | None = Query(
        default=None,
        alias="type",
        description="Unificado: matchea event_type o audience (ej. 'nueva_orden' o 'clientes')",
    ),
) -> PaginatedNotifications:
    if event_type and event_type not in EVENT_TYPES:
        raise ValidationError(f"event_type inválido: '{event_type}'")
    if audience and audience not in AUDIENCES:
        raise ValidationError(f"audience inválido: '{audience}'")
    if type_filter and type_filter not in EVENT_TYPES and type_filter not in AUDIENCES:
        raise ValidationError(f"type inválido: '{type_filter}'")

    filters = [NotificationModel.organization_id == DEFAULT_ORG]
    if origin:
        filters.append(NotificationModel.origin == origin)
    if event_type:
        filters.append(NotificationModel.event_type == event_type)
    if audience:
        filters.append(NotificationModel.audience == audience)
    if type_filter:
        conditions = []
        if type_filter in EVENT_TYPES:
            conditions.append(NotificationModel.event_type == type_filter)
        if type_filter in AUDIENCES:
            conditions.append(NotificationModel.audience == type_filter)
        filters.append(or_(*conditions))

    count_stmt = select(func.count()).select_from(NotificationModel).where(*filters)
    total = (await session.execute(count_stmt)).scalar() or 0

    stmt = (
        select(NotificationModel)
        .where(*filters)
        .order_by(NotificationModel.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await session.execute(stmt)
    items = []
    for notif in result.scalars().all():
        rc = await session.execute(
            select(func.count())
            .select_from(NotificationRecipientModel)
            .where(NotificationRecipientModel.notification_id == notif.id)
        )
        items.append(
            NotificationResponse(
                id=notif.id,
                title=notif.title,
                message=notif.message,
                origin=notif.origin,
                audience=notif.audience,
                event_type=notif.event_type,
                type=_unified_type(notif),
                related_order_id=notif.related_order_id,
                created_at=notif.created_at.isoformat(),
                recipients_count=rc.scalar() or 0,
            )
        )

    return PaginatedNotifications(items=items, total=total, page=page, page_size=page_size)


@router.post(
    "",
    response_model=NotificationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear notificación manual (broadcast)",
    description=(
        "Envía una notificación a todos los clientes, personal, o ambos.\n"
        "Se registra en la bandeja de cada destinatario y se envía push real "
        "por FCM (o simulado en logs si no hay credenciales configuradas)."
    ),
    dependencies=[Depends(PermissionChecker("notificaciones", "create"))],
)
async def create_notification(
    body: CreateNotificationRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> NotificationResponse:
    from app.modules.clients.infrastructure.models import ClientModel
    from app.modules.mobile_auth.infrastructure.models import DeviceTokenModel
    from app.modules.staff.infrastructure.models import StaffModel

    notif = NotificationModel(
        organization_id=DEFAULT_ORG,
        title=body.title,
        message=body.message,
        origin="web",
        audience=body.audience,
        created_by=admin_id,
    )
    session.add(notif)
    await session.flush()
    await session.refresh(notif)

    recipients_count = 0

    if body.audience in ("personal", "todos"):
        staff_stmt = select(StaffModel.id).where(
            and_(
                StaffModel.organization_id == DEFAULT_ORG,
                StaffModel.is_active.is_(True),
                StaffModel.deleted_at.is_(None),
            )
        )
        staff_result = await session.execute(staff_stmt)
        staff_ids = [staff_id for (staff_id,) in staff_result.all()]

        devices_result = await session.execute(
            select(DeviceTokenModel.staff_id, DeviceTokenModel.token).where(
                DeviceTokenModel.staff_id.in_(staff_ids)
            )
        )
        staff_tokens: dict[UUID, list[str]] = {}
        for owner_id, token in devices_result.all():
            staff_tokens.setdefault(owner_id, []).append(token)

        all_staff_tokens = [t for tokens in staff_tokens.values() for t in tokens]
        push_result = await send_push(
            all_staff_tokens,
            title=body.title,
            body=body.message,
            data={"related_order_id": str(notif.related_order_id)} if notif.related_order_id else None,
        )
        if push_result.simulated:
            logger.warning(f"📲 PUSH (simulado, sin credenciales FCM) → {len(all_staff_tokens)} staff device(s) | {body.title}")
        else:
            logger.warning(f"📲 PUSH enviado → {push_result.sent_count}/{len(all_staff_tokens)} staff device(s) | {body.title}")
        if push_result.invalid_tokens:
            await session.execute(
                delete(DeviceTokenModel).where(DeviceTokenModel.token.in_(push_result.invalid_tokens))
            )
            logger.warning(f"Eliminados {len(push_result.invalid_tokens)} device token(s) de staff inválidos (FCM)")
            invalid_set = set(push_result.invalid_tokens)
            for owner_id, tokens in staff_tokens.items():
                staff_tokens[owner_id] = [t for t in tokens if t not in invalid_set]

        for staff_id in staff_ids:
            tokens = staff_tokens.get(staff_id, [])
            recipient = NotificationRecipientModel(
                notification_id=notif.id,
                staff_id=staff_id,
                push_sent=bool(tokens),
                push_sent_at=datetime.now(UTC) if tokens else None,
            )
            session.add(recipient)
            recipients_count += 1

    if body.audience in ("clientes", "todos"):
        client_stmt = select(ClientModel.id).where(
            and_(
                ClientModel.organization_id == DEFAULT_ORG,
                ClientModel.is_active.is_(True),
                ClientModel.deleted_at.is_(None),
            )
        )
        client_result = await session.execute(client_stmt)
        client_ids = [client_id for (client_id,) in client_result.all()]

        devices_result = await session.execute(
            select(DeviceTokenModel.client_id, DeviceTokenModel.token).where(
                DeviceTokenModel.client_id.in_(client_ids)
            )
        )
        client_tokens: dict[UUID, list[str]] = {}
        for owner_id, token in devices_result.all():
            client_tokens.setdefault(owner_id, []).append(token)

        all_client_tokens = [t for tokens in client_tokens.values() for t in tokens]
        push_result = await send_push(
            all_client_tokens,
            title=body.title,
            body=body.message,
            data={"related_order_id": str(notif.related_order_id)} if notif.related_order_id else None,
        )
        if push_result.simulated:
            logger.warning(f"📲 PUSH (simulado, sin credenciales FCM) → {len(all_client_tokens)} client device(s) | {body.title}")
        else:
            logger.warning(f"📲 PUSH enviado → {push_result.sent_count}/{len(all_client_tokens)} client device(s) | {body.title}")
        if push_result.invalid_tokens:
            await session.execute(
                delete(DeviceTokenModel).where(DeviceTokenModel.token.in_(push_result.invalid_tokens))
            )
            logger.warning(f"Eliminados {len(push_result.invalid_tokens)} device token(s) de cliente inválidos (FCM)")
            invalid_set = set(push_result.invalid_tokens)
            for owner_id, tokens in client_tokens.items():
                client_tokens[owner_id] = [t for t in tokens if t not in invalid_set]

        for client_id in client_ids:
            tokens = client_tokens.get(client_id, [])
            recipient = NotificationRecipientModel(
                notification_id=notif.id,
                client_id=client_id,
                push_sent=bool(tokens),
                push_sent_at=datetime.now(UTC) if tokens else None,
            )
            session.add(recipient)
            recipients_count += 1

    await session.flush()

    return NotificationResponse(
        id=notif.id,
        title=notif.title,
        message=notif.message,
        origin=notif.origin,
        audience=notif.audience,
        event_type=notif.event_type,
        type=_unified_type(notif),
        related_order_id=notif.related_order_id,
        created_at=notif.created_at.isoformat(),
        recipients_count=recipients_count,
    )


@router.get(
    "/{notification_id}/recipients",
    response_model=list[RecipientResponse],
    summary="Ver destinatarios de una notificación",
    dependencies=[Depends(PermissionChecker("notificaciones", "view"))],
)
async def get_recipients(notification_id: UUID, session: DbSession) -> list[RecipientResponse]:
    stmt = select(NotificationRecipientModel).where(
        NotificationRecipientModel.notification_id == notification_id
    )
    result = await session.execute(stmt)
    return [
        RecipientResponse(
            id=r.id,
            staff_id=r.staff_id,
            client_id=r.client_id,
            is_read=r.is_read,
            read_at=r.read_at.isoformat() if r.read_at else None,
            push_sent=r.push_sent,
        )
        for r in result.scalars().all()
    ]


@router.patch(
    "/read/{recipient_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Marcar notificación como leída (admin)",
    description=(
        "Utilidad de backoffice para marcar como leída la notificación de "
        "cualquier destinatario (soporte/gestión). La app móvil usa "
        "`PATCH /me/notifications/read/{id}`, con ownership verificado en vez "
        "de permiso de módulo.\n\n"
        "**Bug de auditoría corregido:** esta ruta no exigía ningún tipo de "
        "autenticación (ni admin ni ownership) — cualquiera con el UUID de un "
        "recipient podía marcarlo leído (IDOR). Ahora exige permiso de admin."
    ),
    dependencies=[Depends(PermissionChecker("notificaciones", "edit"))],
)
async def mark_as_read(recipient_id: UUID, session: DbSession) -> None:
    model = await session.get(NotificationRecipientModel, recipient_id)
    if model is None:
        raise EntityNotFoundError("NotificationRecipient", str(recipient_id))
    model.is_read = True
    model.read_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# ME (cliente/personal autenticados — app móvil)
# ============================================================


class MyNotificationResponse(BaseModel):
    recipient_id: UUID
    notification_id: UUID
    title: str
    message: str
    type: str
    related_order_id: UUID | None = None
    is_read: bool
    read_at: str | None = None
    created_at: str


@me_router.get(
    "/me/notifications",
    response_model=list[MyNotificationResponse],
    summary="Mis notificaciones (cliente o personal)",
)
async def list_my_notifications(
    principal: CurrentPrincipal,
    session: DbSession,
    unread_only: bool = Query(default=False),
) -> list[MyNotificationResponse]:
    owner_col = (
        NotificationRecipientModel.client_id
        if principal.role == "client"
        else NotificationRecipientModel.staff_id
    )
    filters = [owner_col == principal.id]
    if unread_only:
        filters.append(NotificationRecipientModel.is_read.is_(False))

    stmt = (
        select(NotificationRecipientModel, NotificationModel)
        .join(NotificationModel, NotificationModel.id == NotificationRecipientModel.notification_id)
        .where(and_(*filters))
        .order_by(NotificationModel.created_at.desc())
    )
    result = await session.execute(stmt)
    return [
        MyNotificationResponse(
            recipient_id=r.id,
            notification_id=n.id,
            title=n.title,
            message=n.message,
            type=_unified_type(n),
            related_order_id=n.related_order_id,
            is_read=r.is_read,
            read_at=r.read_at.isoformat() if r.read_at else None,
            created_at=n.created_at.isoformat(),
        )
        for r, n in result.all()
    ]


@me_router.patch(
    "/me/notifications/read/{recipient_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Marcar mi notificación como leída (ownership verificado)",
    description=(
        "Versión para app móvil de `PATCH /notifications/read/{id}` (esa exige "
        "permiso de admin; esta valida ownership): 404 si el recipient no "
        "pertenece al cliente/personal autenticado."
    ),
)
async def mark_my_notification_read(
    recipient_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> None:
    model = await session.get(NotificationRecipientModel, recipient_id)
    owner_id = getattr(model, f"{principal.role}_id", None) if model is not None else None
    if model is None or owner_id != principal.id:
        raise EntityNotFoundError("NotificationRecipient", str(recipient_id))
    model.is_read = True
    model.read_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# MINE (admin autenticado — campanita del backoffice)
# ============================================================


class UnreadCountResponse(BaseModel):
    count: int


@router.get(
    "/mine/unread-count",
    response_model=UnreadCountResponse,
    summary="Contador de notificaciones no leídas (admin autenticado)",
    description=(
        "Para la campanita del backoffice — solo exige estar autenticado como "
        "admin (sin permiso de módulo 'notificaciones'), igual que "
        "`GET /auth/me`. Pensado para polling periódico desde el frontend."
    ),
)
async def get_my_unread_count(admin_id: CurrentAdminId, session: DbSession) -> UnreadCountResponse:
    stmt = select(func.count()).select_from(NotificationRecipientModel).where(
        NotificationRecipientModel.admin_id == admin_id,
        NotificationRecipientModel.is_read.is_(False),
    )
    count = (await session.execute(stmt)).scalar() or 0
    return UnreadCountResponse(count=count)


@router.get(
    "/mine",
    response_model=list[MyNotificationResponse],
    summary="Mis notificaciones (admin autenticado)",
    description="Últimas notificaciones dirigidas a este admin, para el dropdown de la campanita.",
)
async def list_my_admin_notifications(
    admin_id: CurrentAdminId,
    session: DbSession,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[MyNotificationResponse]:
    filters = [NotificationRecipientModel.admin_id == admin_id]
    if unread_only:
        filters.append(NotificationRecipientModel.is_read.is_(False))

    stmt = (
        select(NotificationRecipientModel, NotificationModel)
        .join(NotificationModel, NotificationModel.id == NotificationRecipientModel.notification_id)
        .where(and_(*filters))
        .order_by(NotificationModel.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return [
        MyNotificationResponse(
            recipient_id=r.id,
            notification_id=n.id,
            title=n.title,
            message=n.message,
            type=_unified_type(n),
            related_order_id=n.related_order_id,
            is_read=r.is_read,
            read_at=r.read_at.isoformat() if r.read_at else None,
            created_at=n.created_at.isoformat(),
        )
        for r, n in result.all()
    ]


@router.patch(
    "/mine/read/{recipient_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Marcar mi notificación como leída (admin, ownership verificado)",
    description="404 si el recipient no pertenece al admin autenticado.",
)
async def mark_my_admin_notification_read(
    recipient_id: UUID, admin_id: CurrentAdminId, session: DbSession
) -> None:
    model = await session.get(NotificationRecipientModel, recipient_id)
    if model is None or model.admin_id != admin_id:
        raise EntityNotFoundError("NotificationRecipient", str(recipient_id))
    model.is_read = True
    model.read_at = datetime.now(UTC)
    await session.flush()


def _unified_type(notif: NotificationModel) -> str:
    """
    Campo 'Tipo' del listado legacy: era un único select de 14 valores que
    mezclaba event_type (10 eventos del sistema) con audience (3 valores de
    broadcast manual). event_type y audience nunca vienen ambos a la vez.
    """
    return notif.event_type or notif.audience or "otro"
