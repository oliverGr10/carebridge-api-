"""
Notificaciones automáticas de eventos del ciclo de vida de una Orden de
Servicio (creado/asignado/cancelado/completado), a diferencia del broadcast
manual de `POST /notifications` (que dispara el admin a un segmento amplio).

Reusa el mismo mecanismo de push ya integrado (`send_push`, Parte FCM) y el
mismo modelo de datos (`NotificationModel`/`NotificationRecipientModel`),
pero con `origin="sistema"` y `event_type` en vez de `audience` — la
separación de conceptos ya documentada en `DEFINICION_TECNICA_NUEVO_SISTEMA.md`
(Notification: NotificationAudience vs. NotificationEventType).
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.push.firebase_push import send_push
from app.modules.notifications.infrastructure.models import (
    NotificationModel,
    NotificationRecipientModel,
)

logger = logging.getLogger(__name__)

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


async def notify_event(
    session: AsyncSession,
    *,
    event_type: str,
    title: str,
    message: str,
    client_ids: list[UUID] | None = None,
    staff_ids: list[UUID] | None = None,
    admin_ids: list[UUID] | None = None,
    related_order_id: UUID | None = None,
) -> None:
    """
    Crea una notificación de sistema + sus destinatarios + push real, en un
    solo paso. No-op silencioso si no hay destinatarios (ej. el cliente
    cancela una orden que todavía no tiene personal asignado — no hay a
    quién avisar, y eso es un caso válido, no un error).

    `created_by` del `NotificationModel` queda SIEMPRE en `None` — esa
    columna tiene FK real a `admins.id` en la BD (aunque el modelo no lo
    declare), pasar un `client_id`/`staff_id` ahí revienta con el mismo
    `IntegrityError` → `409` engañoso ya documentado en "Bug encontrado
    durante Parte 3". Un evento de sistema no lo "crea" ningún admin — eso
    es distinto de `admin_ids`, que son destinatarios, no autores.

    `admin_ids` no recibe push (los admins consumen esto vía la campanita
    del backoffice, que hace polling sobre `notification_recipients`, no
    FCM) — solo se crea el `NotificationRecipientModel` correspondiente.
    """
    from app.modules.mobile_auth.infrastructure.models import DeviceTokenModel

    client_ids = list(dict.fromkeys(client_ids or []))
    staff_ids = list(dict.fromkeys(staff_ids or []))
    admin_ids = list(dict.fromkeys(admin_ids or []))
    if not client_ids and not staff_ids and not admin_ids:
        return

    notif = NotificationModel(
        organization_id=DEFAULT_ORG,
        title=title,
        message=message,
        origin="sistema",
        event_type=event_type,
        related_order_id=related_order_id,
        created_by=None,
    )
    session.add(notif)
    await session.flush()
    await session.refresh(notif)

    tokens_by_owner: dict[UUID, list[str]] = {}
    if staff_ids:
        result = await session.execute(
            select(DeviceTokenModel.staff_id, DeviceTokenModel.token).where(
                DeviceTokenModel.staff_id.in_(staff_ids)
            )
        )
        for owner_id, token in result.all():
            tokens_by_owner.setdefault(owner_id, []).append(token)
    if client_ids:
        result = await session.execute(
            select(DeviceTokenModel.client_id, DeviceTokenModel.token).where(
                DeviceTokenModel.client_id.in_(client_ids)
            )
        )
        for owner_id, token in result.all():
            tokens_by_owner.setdefault(owner_id, []).append(token)

    all_tokens = [t for tokens in tokens_by_owner.values() for t in tokens]
    push_result = await send_push(
        all_tokens,
        title=title,
        body=message,
        data={"related_order_id": str(related_order_id)} if related_order_id else None,
    )

    if push_result.invalid_tokens:
        await session.execute(
            delete(DeviceTokenModel).where(DeviceTokenModel.token.in_(push_result.invalid_tokens))
        )
        invalid_set = set(push_result.invalid_tokens)
        for owner_id, tokens in tokens_by_owner.items():
            tokens_by_owner[owner_id] = [t for t in tokens if t not in invalid_set]

    for staff_id in staff_ids:
        tokens = tokens_by_owner.get(staff_id, [])
        session.add(
            NotificationRecipientModel(
                notification_id=notif.id,
                staff_id=staff_id,
                push_sent=bool(tokens),
                push_sent_at=datetime.now(UTC) if tokens else None,
            )
        )
    for client_id in client_ids:
        tokens = tokens_by_owner.get(client_id, [])
        session.add(
            NotificationRecipientModel(
                notification_id=notif.id,
                client_id=client_id,
                push_sent=bool(tokens),
                push_sent_at=datetime.now(UTC) if tokens else None,
            )
        )
    for admin_id in admin_ids:
        session.add(NotificationRecipientModel(notification_id=notif.id, admin_id=admin_id))
    await session.flush()

    total_recipients = len(staff_ids) + len(client_ids) + len(admin_ids)
    if push_result.simulated:
        logger.warning(
            f"📲 PUSH evento (simulado) → {event_type} | {total_recipients} destinatario(s) | {title}"
        )
    else:
        logger.warning(
            f"📲 PUSH evento enviado → {event_type} | {push_result.sent_count}/{len(all_tokens)} device(s) | {title}"
        )
