"""
Accounts Module — Application Layer: Flujos de contraseña.

Casos de uso:
- ForgotPasswordUseCase: genera token/OTP y envía email
- ResetPasswordUseCase: verifica token/OTP y cambia contraseña
- ChangePasswordUseCase: cambia contraseña de usuario logueado
- RefreshTokenUseCase: renueva access token con refresh token
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import bcrypt
from jose import JWTError, jwt
from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.modules.accounts.infrastructure.email_service import EmailService
from app.modules.accounts.infrastructure.models import AdminModel
from app.shared.domain.exceptions import AuthenticationError, EntityNotFoundError, ValidationError


class ForgotPasswordUseCase:
    """
    Solicitar reset de contraseña.

    Flujo:
    1. Busca usuario por email
    2. Genera token (link) o OTP (6 dígitos)
    3. Guarda hash en DB con expiración
    4. Envía email
    5. NUNCA revela si el email existe o no (seguridad)
    """

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._email_service = EmailService()

    async def execute(self, email: str, method: str = "link") -> dict[str, str]:
        """
        Inicia el flujo de reset.

        Args:
            email: Correo del usuario
            method: 'link' (backoffice) o 'otp' (app móvil)

        Returns:
            Mensaje genérico (nunca revela si el email existe)
        """
        from app.modules.accounts.infrastructure.models import AdminModel

        result = await self._session.execute(
            select(AdminModel).where(
                and_(
                    AdminModel.email == email,
                    AdminModel.deleted_at.is_(None),
                    AdminModel.is_active.is_(True),
                )
            )
        )
        admin = result.scalar_one_or_none()

        if admin is not None:
            await self._create_and_send_token(admin, method)

        # Siempre retornar el mismo mensaje (evita enumeración de emails)
        return {
            "message": (
                "Si el correo está registrado, recibirás instrucciones "
                "para restablecer tu contraseña."
            )
        }

    async def _create_and_send_token(self, admin: AdminModel, method: str) -> None:
        """Genera token/OTP, guarda en DB y envía email."""
        from app.modules.accounts.infrastructure.models_reset import (
            PasswordResetTokenModel,
        )

        if method == "otp":
            otp = "".join([str(secrets.randbelow(10)) for _ in range(6)])
            raw_token = otp
            token_hash = hashlib.sha256(otp.encode()).hexdigest()
            expires_at = datetime.now(UTC) + timedelta(minutes=10)
        else:
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
            otp = None
            expires_at = datetime.now(UTC) + timedelta(hours=1)

        await self._session.execute(
            update(PasswordResetTokenModel)
            .where(
                and_(
                    PasswordResetTokenModel.admin_id == admin.id,
                    PasswordResetTokenModel.used_at.is_(None),
                )
            )
            .values(used_at=datetime.now(UTC))
        )

        reset_token = PasswordResetTokenModel(
            admin_id=admin.id,
            token_hash=token_hash,
            otp_code=otp,
            method=method,
            email=admin.email,
            expires_at=expires_at,
        )
        self._session.add(reset_token)
        await self._session.flush()

        name = f"{admin.first_name} {admin.last_name}"
        if method == "otp":
            msg = self._email_service.build_otp_email(name, raw_token)
        else:
            msg = self._email_service.build_reset_link_email(name, raw_token)

        msg.to = admin.email
        await self._email_service.send(msg)


class ResetPasswordUseCase:
    """
    Verificar token/OTP y establecer nueva contraseña.

    Validaciones:
    - Token/OTP existe y no fue usado
    - No está expirado
    - Se marca como usado tras éxito
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def execute(self, token: str, new_password: str) -> dict[str, str]:
        """
        Resetea la contraseña.

        Args:
            token: El token del link o el código OTP de 6 dígitos
            new_password: Nueva contraseña (mínimo 8 caracteres)
        """
        from app.modules.accounts.infrastructure.models_reset import (
            PasswordResetTokenModel,
        )

        if len(new_password) < 8:
            raise ValidationError("La contraseña debe tener al menos 8 caracteres")

        token_hash = hashlib.sha256(token.encode()).hexdigest()

        result = await self._session.execute(
            select(PasswordResetTokenModel).where(
                and_(
                    PasswordResetTokenModel.token_hash == token_hash,
                    PasswordResetTokenModel.used_at.is_(None),
                    PasswordResetTokenModel.expires_at > datetime.now(UTC),
                )
            )
        )
        reset_record = result.scalar_one_or_none()

        if reset_record is None:
            raise AuthenticationError("Token inválido o expirado. Solicita uno nuevo.")

        new_hash = bcrypt.hashpw(new_password.encode("utf-8"), bcrypt.gensalt(12)).decode("utf-8")

        if reset_record.admin_id:
            await self._session.execute(
                update(AdminModel)
                .where(AdminModel.id == reset_record.admin_id)
                .values(password_hash=new_hash, failed_login_attempts=0, locked_until=None)
            )
        elif reset_record.staff_id:
            from app.modules.staff.infrastructure.models import StaffModel

            await self._session.execute(
                update(StaffModel)
                .where(StaffModel.id == reset_record.staff_id)
                .values(password_hash=new_hash, failed_login_attempts=0, locked_until=None)
            )
        elif reset_record.client_id:
            from app.modules.clients.infrastructure.models import ClientModel

            await self._session.execute(
                update(ClientModel)
                .where(ClientModel.id == reset_record.client_id)
                .values(password_hash=new_hash, failed_login_attempts=0, locked_until=None)
            )

        reset_record.used_at = datetime.now(UTC)
        await self._session.flush()

        return {"message": "Contraseña actualizada exitosamente"}


class ChangePasswordUseCase:
    """Cambiar contraseña estando logueado (requiere contraseña actual)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def execute(
        self, admin_id: UUID, current_password: str, new_password: str
    ) -> dict[str, str]:
        if len(new_password) < 8:
            raise ValidationError("La contraseña debe tener al menos 8 caracteres")

        result = await self._session.execute(select(AdminModel).where(AdminModel.id == admin_id))
        admin = result.scalar_one_or_none()
        if admin is None:
            raise EntityNotFoundError("Admin", str(admin_id))

        if not bcrypt.checkpw(
            current_password.encode("utf-8"),
            admin.password_hash.encode("utf-8"),
        ):
            raise AuthenticationError("Contraseña actual incorrecta")

        admin.password_hash = bcrypt.hashpw(
            new_password.encode("utf-8"), bcrypt.gensalt(12)
        ).decode("utf-8")
        await self._session.flush()

        return {"message": "Contraseña actualizada exitosamente"}


class RefreshTokenUseCase:
    """
    Renovar access token usando el refresh token.

    El refresh token se valida (firma + expiración) y se emite
    un nuevo access token sin pedir credenciales.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def execute(self, refresh_token: str) -> dict[str, str]:
        try:
            payload = jwt.decode(
                refresh_token,
                self._settings.jwt_secret,
                algorithms=[self._settings.jwt_algorithm],
            )
        except JWTError as e:
            raise AuthenticationError("Refresh token inválido o expirado") from e

        if payload.get("type") != "refresh":
            raise AuthenticationError("Token no es de tipo refresh")

        admin_id = payload["sub"]
        expire = datetime.now(UTC) + timedelta(
            minutes=self._settings.jwt_access_token_expire_minutes
        )
        new_payload = {
            "sub": admin_id,
            "type": "access",
            "exp": expire,
        }
        access_token = jwt.encode(
            new_payload,
            self._settings.jwt_secret,
            algorithm=self._settings.jwt_algorithm,
        )
        return {"access_token": access_token, "token_type": "Bearer"}
