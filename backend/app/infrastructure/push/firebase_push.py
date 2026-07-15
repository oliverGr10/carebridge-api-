"""
Infrastructure — Push notifications reales vía Firebase Cloud Messaging (FCM).

Antes solo se logueaba "📲 PUSH (simulado)". Este módulo reemplaza eso por
un envío real usando el Firebase Admin SDK, con fallback a modo simulado
si no hay credenciales configuradas (dev/CI sin el secreto no se rompe).

El SDK de Firebase es síncrono (usa httpx/requests por debajo, no asyncio),
así que el envío corre en un thread aparte (`asyncio.to_thread`) para no
bloquear el event loop.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path

import firebase_admin
from firebase_admin import credentials, messaging

from app.config import get_settings

logger = logging.getLogger(__name__)

_app: firebase_admin.App | None = None
_init_failed = False


@dataclass
class PushResult:
    sent_count: int = 0
    # Tokens que FCM reportó como inválidos/no registrados — hay que
    # borrarlos de `device_tokens` para no seguir intentando enviarles.
    invalid_tokens: list[str] = field(default_factory=list)
    simulated: bool = False


def _get_app() -> firebase_admin.App | None:
    """Inicializa la app de Firebase una sola vez (lazy singleton).

    Devuelve `None` si no hay `firebase_credentials_path` configurado o si
    la credencial es inválida — en ese caso el caller cae a modo simulado
    en vez de reventar, para no bloquear el arranque del backend en
    entornos sin el secreto (dev local, CI)."""
    global _app, _init_failed
    if _app is not None:
        return _app
    if _init_failed:
        return None

    path = get_settings().firebase_credentials_path
    if not path:
        return None

    if not Path(path).is_file():
        logger.warning(f"FIREBASE_CREDENTIALS_PATH apunta a un archivo inexistente: {path}")
        _init_failed = True
        return None

    try:
        cred = credentials.Certificate(path)
        _app = firebase_admin.initialize_app(cred)
        return _app
    except Exception:
        logger.exception("No se pudo inicializar Firebase Admin SDK — cayendo a push simulado")
        _init_failed = True
        return None


def _send_sync(tokens: list[str], title: str, body: str, data: dict[str, str] | None) -> PushResult:
    app = _get_app()
    if app is None:
        for token in tokens:
            logger.warning(f"📲 PUSH (simulado, sin credenciales FCM) → {token[:12]}... | {title}")
        return PushResult(sent_count=0, simulated=True)

    message = messaging.MulticastMessage(
        notification=messaging.Notification(title=title, body=body),
        data=data or {},
        tokens=tokens,
    )
    response = messaging.send_each_for_multicast(message, app=app)

    invalid_tokens: list[str] = []
    for token, result in zip(tokens, response.responses, strict=True):
        if result.success:
            continue
        # Errores permanentes (el token nunca va a funcionar, sea cual sea
        # el próximo intento) → se borra de `device_tokens`:
        #   UNREGISTERED       — app desinstalada / token revocado por FCM.
        #   SENDER_ID_MISMATCH — token de otro proyecto Firebase.
        #   INVALID_ARGUMENT   — token con formato inválido/corrupto
        #                        (confirmado en vivo con datos demo: un
        #                        string que no es un token FCM real cae acá,
        #                        no en UNREGISTERED).
        # Cualquier otro error (rate limit, red, servicio caído) se deja
        # para reintentar después — no se borra el token de una.
        error_code = getattr(result.exception, "code", None)
        if error_code in ("UNREGISTERED", "SENDER_ID_MISMATCH", "INVALID_ARGUMENT"):
            invalid_tokens.append(token)
        else:
            logger.warning(f"FCM push falló para un token (no se borra): {result.exception}")

    return PushResult(sent_count=response.success_count, invalid_tokens=invalid_tokens)


async def send_push(
    tokens: list[str],
    title: str,
    body: str,
    data: dict[str, str] | None = None,
) -> PushResult:
    """Envía un push real a `tokens`. Si no hay credenciales configuradas,
    loguea como simulado (mismo comportamiento que antes de esta
    integración) y no falla. Trocea en lotes de 500 — límite duro de FCM
    por llamada a `sendEachForMulticast`."""
    if not tokens:
        return PushResult()

    FCM_BATCH_SIZE = 500
    total = PushResult()
    for i in range(0, len(tokens), FCM_BATCH_SIZE):
        batch = tokens[i : i + FCM_BATCH_SIZE]
        result = await asyncio.to_thread(_send_sync, batch, title, body, data)
        total.sent_count += result.sent_count
        total.invalid_tokens.extend(result.invalid_tokens)
        total.simulated = total.simulated or result.simulated
    return total
