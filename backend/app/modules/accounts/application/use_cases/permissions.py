"""
Accounts Module — Application Layer: Gestión de permisos por admin.

Casos de uso para asignar/revocar permisos granulares por módulo.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.accounts.infrastructure.models import (
    AdminModulePermissionModel,
    ModuleModel,
)


@dataclass
class PermissionAssignment:
    """Un permiso a asignar a un admin."""

    module_code: str
    can_view: bool = False
    can_create: bool = False
    can_edit: bool = False
    can_delete: bool = False


class SetAdminPermissionsUseCase:
    """
    Reemplaza TODOS los permisos de un admin con los nuevos proporcionados.

    Estrategia: delete all + insert new (más simple que diff).
    Esto se ejecuta en una sola transacción.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def execute(
        self, admin_id: UUID, permissions: list[PermissionAssignment]
    ) -> list[PermissionAssignment]:
        await self._session.execute(
            delete(AdminModulePermissionModel).where(
                AdminModulePermissionModel.admin_id == admin_id
            )
        )

        for perm in permissions:
            module = await self._session.execute(
                select(ModuleModel).where(ModuleModel.code == perm.module_code)
            )
            module_row = module.scalar_one_or_none()
            if module_row is None:
                continue  # Ignorar módulos inválidos

            new_perm = AdminModulePermissionModel(
                admin_id=admin_id,
                module_id=module_row.id,
                can_view=perm.can_view,
                can_create=perm.can_create,
                can_edit=perm.can_edit,
                can_delete=perm.can_delete,
            )
            self._session.add(new_perm)

        await self._session.flush()
        return permissions
