"""
Mobile Auth Module — JWT y hashing de tokens de refresh.

Los access tokens de staff/client llevan claim `role` ("staff"|"client") y el
id del dueño en `sub`. Los tokens de admin (accounts/login.py) no llevan
`role` — /auth/refresh trata su ausencia (o "admin") como el flujo legacy,
sin tocar ese código.

A diferencia del refresh de admin (stateless, solo valida firma+exp), el
refresh de staff/client es *stateful*: cada login inserta una fila en
`refresh_tokens` con el hash del JWT, y cada uso de /auth/refresh la revoca
e inserta una nueva (rotación), permitiendo revocar sesiones individuales
(logout) sin invalidar el secreto JWT global.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from jose import jwt

from app.config import Settings

REFRESH_TOKEN_EXPIRE_DAYS = 30


def create_access_token(*, subject: UUID, role: str, settings: Settings) -> str:
    expire = datetime.now(UTC) + timedelta(minutes=settings.jwt_access_token_expire_minutes)
    payload = {"sub": str(subject), "role": role, "type": "access", "exp": expire}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_refresh_token(*, subject: UUID, role: str, settings: Settings) -> tuple[str, datetime]:
    """Crea el JWT de refresh. Retorna (token, expires_at) — el llamador es
    responsable de persistir hash_token(token) en `refresh_tokens`."""
    expire = datetime.now(UTC) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": str(subject),
        "role": role,
        "type": "refresh",
        "jti": secrets.token_hex(16),
        "exp": expire,
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, expire


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()
