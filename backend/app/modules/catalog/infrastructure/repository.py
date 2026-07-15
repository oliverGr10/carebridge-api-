"""
Catalog Module — Infrastructure: Repository.
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.domain.entities import (
    Profession,
    Service,
    ServiceCategory,
    ServiceLevel,
    ServiceType,
)
from app.modules.catalog.infrastructure.models import (
    ServiceCategoryModel,
    ServiceModel,
    ServiceTypeModel,
)


class SqlAlchemyCatalogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_categories(self, organization_id: UUID) -> list[ServiceCategory]:
        stmt = (
            select(ServiceCategoryModel)
            .where(
                and_(
                    ServiceCategoryModel.organization_id == organization_id,
                    ServiceCategoryModel.deleted_at.is_(None),
                )
            )
            .order_by(ServiceCategoryModel.sort_order)
        )
        result = await self._session.execute(stmt)
        return [self._cat_to_domain(m) for m in result.scalars().all()]

    async def get_category(self, category_id: UUID) -> ServiceCategory | None:
        stmt = select(ServiceCategoryModel).where(
            and_(ServiceCategoryModel.id == category_id, ServiceCategoryModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._cat_to_domain(model) if model else None

    async def save_category(self, cat: ServiceCategory, *, is_new: bool = False) -> ServiceCategory:
        if is_new:
            model = ServiceCategoryModel(
                organization_id=cat.organization_id,
                name=cat.name,
                is_active=cat.is_active,
                sort_order=cat.sort_order,
            )
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)
            return self._cat_to_domain(model)
        else:
            from sqlalchemy import update as sa_update

            stmt = (
                sa_update(ServiceCategoryModel)
                .where(ServiceCategoryModel.id == cat.id)
                .values(name=cat.name, is_active=cat.is_active, sort_order=cat.sort_order)
            )
            await self._session.execute(stmt)
            await self._session.flush()
            return await self.get_category(cat.id)  # type: ignore

    async def delete_category(self, category_id: UUID) -> None:
        model = await self._session.get(ServiceCategoryModel, category_id)
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    async def list_services(self, category_id: UUID) -> list[Service]:
        stmt = (
            select(ServiceModel)
            .where(and_(ServiceModel.category_id == category_id, ServiceModel.deleted_at.is_(None)))
            .order_by(ServiceModel.sort_order)
        )
        result = await self._session.execute(stmt)
        return [self._svc_to_domain(m) for m in result.scalars().all()]

    async def get_service(self, service_id: UUID) -> Service | None:
        stmt = select(ServiceModel).where(
            and_(ServiceModel.id == service_id, ServiceModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._svc_to_domain(model) if model else None

    async def save_service(self, svc: Service, organization_id: UUID) -> Service:
        existing = await self._session.get(ServiceModel, svc.id) if svc.id else None
        if existing is None:
            model = ServiceModel(
                category_id=svc.category_id,
                organization_id=organization_id,
                name=svc.name,
                is_active=svc.is_active,
                sort_order=svc.sort_order,
            )
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)
            return self._svc_to_domain(model)
        else:
            existing.name = svc.name
            existing.is_active = svc.is_active
            existing.sort_order = svc.sort_order
            await self._session.flush()
            return self._svc_to_domain(existing)

    async def delete_service(self, service_id: UUID) -> None:
        model = await self._session.get(ServiceModel, service_id)
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    async def list_service_types(self, service_id: UUID) -> list[ServiceType]:
        stmt = (
            select(ServiceTypeModel)
            .where(
                and_(
                    ServiceTypeModel.service_id == service_id, ServiceTypeModel.deleted_at.is_(None)
                )
            )
            .order_by(ServiceTypeModel.sort_order)
        )
        result = await self._session.execute(stmt)
        return [self._st_to_domain(m) for m in result.scalars().all()]

    async def get_service_type(self, service_type_id: UUID) -> ServiceType | None:
        stmt = select(ServiceTypeModel).where(
            and_(ServiceTypeModel.id == service_type_id, ServiceTypeModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._st_to_domain(model) if model else None

    async def save_service_type(self, st: ServiceType, organization_id: UUID) -> ServiceType:
        existing = await self._session.get(ServiceTypeModel, st.id) if st.id else None
        if existing is None:
            model = ServiceTypeModel(
                service_id=st.service_id,
                organization_id=organization_id,
                name=st.name,
                description=st.description,
                price=st.price,
                profession=st.profession.value,
                level=st.level.value,
                sunday_surcharge_percent=st.sunday_surcharge_percent,
                requires_material=st.requires_material,
                requires_substance=st.requires_substance,
                is_active=st.is_active,
                sort_order=st.sort_order,
            )
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)
            return self._st_to_domain(model)
        else:
            existing.name = st.name
            existing.description = st.description
            existing.price = st.price
            existing.profession = st.profession.value
            existing.level = st.level.value
            existing.sunday_surcharge_percent = st.sunday_surcharge_percent
            existing.requires_material = st.requires_material
            existing.requires_substance = st.requires_substance
            existing.is_active = st.is_active
            existing.sort_order = st.sort_order
            await self._session.flush()
            return self._st_to_domain(existing)

    async def delete_service_type(self, service_type_id: UUID) -> None:
        model = await self._session.get(ServiceTypeModel, service_type_id)
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    def _cat_to_domain(self, model: ServiceCategoryModel) -> ServiceCategory:
        services = []
        if model.services:
            services = [self._svc_to_domain(s) for s in model.services if s.deleted_at is None]
        return ServiceCategory(
            id=model.id,
            organization_id=model.organization_id,
            name=model.name,
            is_active=model.is_active,
            sort_order=model.sort_order,
            services=services,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    def _svc_to_domain(self, model: ServiceModel) -> Service:
        types = []
        if model.service_types:
            types = [self._st_to_domain(t) for t in model.service_types if t.deleted_at is None]
        return Service(
            id=model.id,
            category_id=model.category_id,
            name=model.name,
            is_active=model.is_active,
            sort_order=model.sort_order,
            service_types=types,
        )

    def _st_to_domain(self, model: ServiceTypeModel) -> ServiceType:
        return ServiceType(
            id=model.id,
            service_id=model.service_id,
            name=model.name,
            description=model.description,
            price=float(model.price) if model.price else None,
            profession=Profession(model.profession),
            level=ServiceLevel(model.level),
            sunday_surcharge_percent=float(model.sunday_surcharge_percent),
            requires_material=model.requires_material,
            requires_substance=model.requires_substance,
            is_active=model.is_active,
            sort_order=model.sort_order,
        )
