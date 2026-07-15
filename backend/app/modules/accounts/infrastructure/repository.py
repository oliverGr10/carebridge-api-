"""
Accounts Module — Infrastructure: Repository Implementation.

Implementa el puerto AdminRepository usando SQLAlchemy.
Patrón Data Mapper: convierte entre AdminModel (tabla) ↔ Admin (dominio).
"""

from datetime import UTC
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.accounts.domain.entities import Admin, ModulePermission, PermissionSection
from app.modules.accounts.domain.ports import AdminRepository
from app.modules.accounts.infrastructure.models import AdminModel


class SqlAlchemyAdminRepository(AdminRepository):
    """Implementación concreta del repositorio de admins con SQLAlchemy."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, admin_id: UUID) -> Admin | None:
        stmt = select(AdminModel).where(
            and_(AdminModel.id == admin_id, AdminModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None
        return self._to_domain(model)

    async def get_by_email(self, email: str, organization_id: UUID) -> Admin | None:
        stmt = select(AdminModel).where(
            and_(
                AdminModel.email == email,
                AdminModel.organization_id == organization_id,
                AdminModel.deleted_at.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None
        return self._to_domain(model)

    async def save(self, admin: Admin) -> Admin:
        existing = await self._session.get(AdminModel, admin.id)
        if existing is None:
            model = self._to_model(admin)
            self._session.add(model)
        else:
            existing.email = admin.email
            existing.first_name = admin.first_name
            existing.last_name = admin.last_name
            existing.is_active = admin.is_active
            existing.failed_login_attempts = admin.failed_login_attempts
            existing.locked_until = admin.locked_until
            existing.last_login_at = admin.last_login_at
            if admin.password_hash:
                existing.password_hash = admin.password_hash

        await self._session.flush()
        return admin

    async def list_all(self, organization_id: UUID) -> list[Admin]:
        stmt = (
            select(AdminModel)
            .where(
                and_(
                    AdminModel.organization_id == organization_id,
                    AdminModel.deleted_at.is_(None),
                )
            )
            .order_by(AdminModel.first_name)
        )
        result = await self._session.execute(stmt)
        models = result.scalars().all()
        return [self._to_domain(m) for m in models]

    async def delete(self, admin_id: UUID) -> None:
        """Soft delete: marca deleted_at con la fecha actual."""
        from datetime import datetime

        stmt = select(AdminModel).where(AdminModel.id == admin_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    def _to_domain(self, model: AdminModel) -> Admin:
        """Convierte un modelo SQLAlchemy a una entidad de dominio."""
        permissions = [
            ModulePermission(
                module_code=p.module.code,
                module_name=p.module.display_name,
                section=PermissionSection(p.module.section),
                can_view=p.can_view,
                can_create=p.can_create,
                can_edit=p.can_edit,
                can_delete=p.can_delete,
            )
            for p in model.permissions
        ]

        return Admin(
            id=model.id,
            organization_id=model.organization_id,
            email=model.email,
            password_hash=model.password_hash,
            first_name=model.first_name,
            last_name=model.last_name,
            is_active=model.is_active,
            is_test_account=model.is_test_account,
            failed_login_attempts=model.failed_login_attempts,
            locked_until=model.locked_until,
            last_login_at=model.last_login_at,
            permissions=permissions,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    def _to_model(self, admin: Admin) -> AdminModel:
        """Convierte una entidad de dominio a un modelo SQLAlchemy."""
        return AdminModel(
            id=admin.id,
            organization_id=admin.organization_id,
            email=admin.email,
            password_hash=admin.password_hash,
            first_name=admin.first_name,
            last_name=admin.last_name,
            is_active=admin.is_active,
            is_test_account=admin.is_test_account,
            failed_login_attempts=admin.failed_login_attempts,
            locked_until=admin.locked_until,
            last_login_at=admin.last_login_at,
        )
