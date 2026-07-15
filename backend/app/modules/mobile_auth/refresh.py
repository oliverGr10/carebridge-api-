"""
Mobile Auth Module — Application: refresh y logout stateful (staff/client).

A diferencia de `accounts/application/use_cases/password.py::RefreshTokenUseCase`
(Admin, stateless — solo valida firma+exp), este use case valida el refresh
token contra la tabla `refresh_tokens` y lo rota en cada uso (revoca el actual,
emite uno nuevo), lo que permite:
- Revocar sesiones individuales (logout) sin invalidar el secreto JWT global.
- Detectar reuso de un refresh ya rotado/revocado (robo de token).
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.modules.mobile_auth.infrastructure.models import RefreshTokenModel
from app.modules.mobile_auth.tokens import create_access_token, create_refresh_token, hash_token
from app.shared.domain.exceptions import AuthenticationError


class MobileRefreshTokenUseCase:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def execute(self, refresh_token: str, *, role: str, subject: str) -> dict[str, str]:
        token_hash = hash_token(refresh_token)
        result = await self._session.execute(
            select(RefreshTokenModel).where(
                and_(
                    RefreshTokenModel.token_hash == token_hash,
                    RefreshTokenModel.revoked_at.is_(None),
                    RefreshTokenModel.expires_at > datetime.now(UTC),
                )
            )
        )
        row = result.scalar_one_or_none()
        owner_id = getattr(row, f"{role}_id", None) if row is not None else None
        if row is None or owner_id is None or str(owner_id) != subject:
            raise AuthenticationError("Refresh token inválido, expirado o revocado")

        # Rotación: revocar el token usado y emitir un par nuevo.
        row.revoked_at = datetime.now(UTC)

        subject_uuid = UUID(subject)
        access_token = create_access_token(subject=subject_uuid, role=role, settings=self._settings)
        new_refresh, expires_at = create_refresh_token(
            subject=subject_uuid, role=role, settings=self._settings
        )
        new_row = RefreshTokenModel(
            token_hash=hash_token(new_refresh),
            expires_at=expires_at,
            **{f"{role}_id": subject_uuid},
        )
        self._session.add(new_row)
        await self._session.flush()

        return {
            "access_token": access_token,
            "refresh_token": new_refresh,
            "token_type": "Bearer",
        }

    async def revoke(self, refresh_token: str) -> None:
        """Logout: revoca la fila correspondiente (no-op si no existe/ya revocada)."""
        token_hash = hash_token(refresh_token)
        await self._session.execute(
            update(RefreshTokenModel)
            .where(
                and_(
                    RefreshTokenModel.token_hash == token_hash,
                    RefreshTokenModel.revoked_at.is_(None),
                )
            )
            .values(revoked_at=datetime.now(UTC))
        )
        await self._session.flush()
