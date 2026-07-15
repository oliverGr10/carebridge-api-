"""
Accounts Module — Application Layer: Login Use Case.

Orquesta el flujo de autenticación usando puertos del dominio.
No contiene lógica de negocio (esa vive en Admin entity) ni detalles de infra.

Patrón: Application Service / Use Case (Clean Architecture).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import bcrypt
from jose import jwt

from app.config import Settings
from app.modules.accounts.domain.entities import Admin
from app.modules.accounts.domain.ports import AdminRepository
from app.shared.domain.exceptions import AuthenticationError


@dataclass
class LoginResult:
    """Resultado exitoso del login."""

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    admin_id: str = ""
    admin_name: str = ""
    permissions: list[dict[str, object]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.permissions is None:
            self.permissions = []


class LoginUseCase:
    """
    Caso de uso: Iniciar sesión como administrador.

    Flujo:
    1. Busca admin por email
    2. Verifica que no esté bloqueado
    3. Verifica contraseña
    4. Registra login exitoso o intento fallido
    5. Genera tokens JWT
    """

    def __init__(self, admin_repo: AdminRepository, settings: Settings) -> None:
        self._admin_repo = admin_repo
        self._settings = settings

    async def execute(self, email: str, password: str, organization_id: UUID) -> LoginResult:
        # 0. Normalizar email (previene bypass por case-sensitivity)
        email = email.strip().lower()

        admin = await self._admin_repo.get_by_email(email, organization_id)
        if admin is None:
            raise AuthenticationError("Credenciales inválidas")

        if not admin.is_active:
            raise AuthenticationError("Cuenta inactiva")

        if admin.is_locked:
            raise AuthenticationError(
                "Cuenta bloqueada por múltiples intentos fallidos. Intente de nuevo en 15 minutos."
            )

        if not bcrypt.checkpw(password.encode("utf-8"), admin.password_hash.encode("utf-8")):
            admin.record_failed_attempt(
                max_attempts=self._settings.max_login_attempts,
                lockout_minutes=self._settings.lockout_duration_minutes,
            )
            await self._admin_repo.save(admin)
            raise AuthenticationError("Credenciales inválidas")

        admin.record_successful_login()
        await self._admin_repo.save(admin)

        access_token = self._create_access_token(admin)
        refresh_token = self._create_refresh_token(admin)

        return LoginResult(
            access_token=access_token,
            refresh_token=refresh_token,
            admin_id=str(admin.id),
            admin_name=admin.full_name,
            permissions=[
                {
                    "module": p.module_code,
                    "can_view": p.can_view,
                    "can_create": p.can_create,
                    "can_edit": p.can_edit,
                    "can_delete": p.can_delete,
                }
                for p in admin.permissions
            ],
        )

    def _create_access_token(self, admin: Admin) -> str:
        expire = datetime.utcnow() + timedelta(
            minutes=self._settings.jwt_access_token_expire_minutes
        )
        payload = {
            "sub": str(admin.id),
            "email": admin.email,
            "org": str(admin.organization_id),
            "type": "access",
            "exp": expire,
        }
        return jwt.encode(
            payload, self._settings.jwt_secret, algorithm=self._settings.jwt_algorithm
        )

    def _create_refresh_token(self, admin: Admin) -> str:
        expire = datetime.utcnow() + timedelta(days=self._settings.jwt_refresh_token_expire_days)
        payload = {
            "sub": str(admin.id),
            "type": "refresh",
            "exp": expire,
        }
        return jwt.encode(
            payload, self._settings.jwt_secret, algorithm=self._settings.jwt_algorithm
        )
