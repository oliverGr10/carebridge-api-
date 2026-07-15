"""
Accounts Module — Domain Layer.

Entidades de dominio para autenticación y permisos.
Python puro — sin dependencias de infraestructura.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.shared.domain.entities import AggregateRoot


class PermissionSection(StrEnum):
    APPS = "apps"
    WEB = "web"


@dataclass
class ModulePermission:
    """Permiso granular de un admin sobre un módulo específico."""

    module_code: str
    module_name: str
    section: PermissionSection
    can_view: bool = False
    can_create: bool = False
    can_edit: bool = False
    can_delete: bool = False


@dataclass
class Admin(AggregateRoot):
    """
    Entidad de dominio: Administrador del backoffice.

    Responsabilidades:
    - Autenticación (email + password)
    - Control de bloqueo por intentos fallidos
    - Permisos granulares por módulo
    """

    organization_id: UUID = field(
        default_factory=lambda: UUID("00000000-0000-0000-0000-000000000001")
    )
    email: str = ""
    password_hash: str = ""
    first_name: str = ""
    last_name: str = ""
    is_active: bool = True
    is_test_account: bool = False
    failed_login_attempts: int = 0
    locked_until: datetime | None = None
    last_login_at: datetime | None = None
    permissions: list[ModulePermission] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @property
    def is_locked(self) -> bool:
        """Verifica si la cuenta está bloqueada por intentos fallidos."""
        if self.locked_until is None:
            return False
        return datetime.utcnow() < self.locked_until

    def record_failed_attempt(self, max_attempts: int, lockout_minutes: int) -> None:
        """Registra un intento fallido. Bloquea si excede el máximo."""
        from datetime import timedelta

        self.failed_login_attempts += 1
        if self.failed_login_attempts >= max_attempts:
            self.locked_until = datetime.utcnow() + timedelta(minutes=lockout_minutes)

    def record_successful_login(self) -> None:
        """Resetea contadores tras login exitoso."""
        self.failed_login_attempts = 0
        self.locked_until = None
        self.last_login_at = datetime.utcnow()

    def has_permission(self, module_code: str, action: str) -> bool:
        """Verifica si tiene permiso para una acción en un módulo."""
        for perm in self.permissions:
            if perm.module_code == module_code:
                return getattr(perm, f"can_{action}", False)
        return False
