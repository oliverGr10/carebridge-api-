"""
Recordatorios automáticos de citas — `recordatorio_cliente`/`recordatorio_personal`
(los 2 eventos del diseño original que necesitaban un scheduler real, que no
existía en el proyecto hasta ahora — sin APScheduler ni cron, un loop
asyncio simple corrido desde el lifespan de FastAPI, ver `app/api/main.py`).

Ventana: recuerda las citas `asignado` cuya `scheduled_at` cae dentro de la
próxima hora y que todavía no tienen `reminder_sent_at` — así el job puede
correr cada 15 minutos sin duplicar avisos (columna `appointments.
reminder_sent_at`, agregada 2026-07-14 solo para este propósito).
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.infrastructure.db.session import async_session_factory
from app.modules.notifications.application.use_cases.notify_event import notify_event
from app.modules.service_orders.infrastructure.models import AppointmentModel, ServiceOrderModel

logger = logging.getLogger(__name__)

REMINDER_WINDOW = timedelta(hours=1)
CHECK_INTERVAL_SECONDS = 15 * 60


async def send_appointment_reminders() -> None:
    """Una pasada: busca citas por recordar y las marca. Sesión propia (no
    viene de un request) — mismo `async_session_factory` que usa
    `get_db_session()`, pero sin el ciclo de vida atado a un endpoint."""
    now = datetime.now(UTC)
    window_end = now + REMINDER_WINDOW

    async with async_session_factory() as session:
        stmt = (
            select(AppointmentModel, ServiceOrderModel)
            .join(ServiceOrderModel, ServiceOrderModel.id == AppointmentModel.order_id)
            .where(
                AppointmentModel.status == "asignado",
                AppointmentModel.staff_id.is_not(None),
                AppointmentModel.scheduled_at >= now,
                AppointmentModel.scheduled_at <= window_end,
                AppointmentModel.reminder_sent_at.is_(None),
            )
        )
        result = await session.execute(stmt)
        rows = result.all()

        for appt, order in rows:
            await notify_event(
                session,
                event_type="recordatorio_cliente",
                title="Tu cita es pronto",
                message=f"Tu orden N.º {order.order_number} tiene una cita programada en menos de 1 hora.",
                client_ids=[order.client_id],
                related_order_id=order.id,
            )
            await notify_event(
                session,
                event_type="recordatorio_personal",
                title="Tienes una cita pronto",
                message=f"Tu cita de la orden N.º {order.order_number} es en menos de 1 hora.",
                staff_ids=[appt.staff_id],
                related_order_id=order.id,
            )
            await session.execute(
                update(AppointmentModel)
                .where(AppointmentModel.id == appt.id)
                .values(reminder_sent_at=now)
            )

        if rows:
            await session.commit()
            logger.warning(f"⏰ Recordatorios enviados para {len(rows)} cita(s)")


async def run_reminder_loop() -> None:
    """Loop infinito — se cancela desde el lifespan al apagar el servidor.
    Cada iteración corre en su propio try/except: un error puntual (ej. un
    problema transitorio de red con Supabase) no debe matar el loop
    completo, solo se reintenta en la siguiente vuelta."""
    while True:
        try:
            await send_appointment_reminders()
        except Exception:
            logger.exception("Error enviando recordatorios de citas")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
