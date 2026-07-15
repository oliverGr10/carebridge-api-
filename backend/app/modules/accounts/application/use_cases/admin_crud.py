"""
Accounts Module — Application Layer: CRUD de Administradores.

Casos de uso para gestión de admins (create, update, list, soft-delete).
"""

from dataclasses import dataclass
from uuid import UUID

import bcrypt

from app.modules.accounts.domain.entities import Admin
from app.modules.accounts.domain.ports import AdminRepository
from app.shared.domain.exceptions import DuplicateEntityError, EntityNotFoundError


@dataclass
class CreateAdminInput:
    """Datos para crear un nuevo administrador."""

    email: str
    password: str
    first_name: str
    last_name: str
    organization_id: UUID


@dataclass
class UpdateAdminInput:
    """Datos para actualizar un administrador existente."""

    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    password: str | None = None
    is_active: bool | None = None


class CreateAdminUseCase:
    """Crear un nuevo administrador con validación de email único."""

    def __init__(self, admin_repo: AdminRepository) -> None:
        self._admin_repo = admin_repo

    async def execute(self, data: CreateAdminInput) -> Admin:
        existing = await self._admin_repo.get_by_email(data.email, data.organization_id)
        if existing is not None:
            raise DuplicateEntityError("Admin", "email", data.email)

        password_hash = bcrypt.hashpw(data.password.encode("utf-8"), bcrypt.gensalt(12)).decode(
            "utf-8"
        )

        admin = Admin(
            organization_id=data.organization_id,
            email=data.email,
            password_hash=password_hash,
            first_name=data.first_name,
            last_name=data.last_name,
        )
        return await self._admin_repo.save(admin)


class UpdateAdminUseCase:
    """Actualizar datos de un administrador existente."""

    def __init__(self, admin_repo: AdminRepository) -> None:
        self._admin_repo = admin_repo

    async def execute(self, admin_id: UUID, data: UpdateAdminInput) -> Admin:
        admin = await self._admin_repo.get_by_id(admin_id)
        if admin is None:
            raise EntityNotFoundError("Admin", str(admin_id))

        if data.first_name is not None:
            admin.first_name = data.first_name
        if data.last_name is not None:
            admin.last_name = data.last_name
        if data.email is not None:
            admin.email = data.email
        if data.is_active is not None:
            admin.is_active = data.is_active
        if data.password is not None:
            admin.password_hash = bcrypt.hashpw(
                data.password.encode("utf-8"), bcrypt.gensalt(12)
            ).decode("utf-8")

        return await self._admin_repo.save(admin)


class ListAdminsUseCase:
    """Listar todos los administradores activos de una organización."""

    def __init__(self, admin_repo: AdminRepository) -> None:
        self._admin_repo = admin_repo

    async def execute(self, organization_id: UUID) -> list[Admin]:
        return await self._admin_repo.list_all(organization_id)


class SoftDeleteAdminUseCase:
    """Soft-delete de un administrador (marca deleted_at)."""

    def __init__(self, admin_repo: AdminRepository) -> None:
        self._admin_repo = admin_repo

    async def execute(self, admin_id: UUID) -> None:
        admin = await self._admin_repo.get_by_id(admin_id)
        if admin is None:
            raise EntityNotFoundError("Admin", str(admin_id))
        await self._admin_repo.delete(admin_id)
