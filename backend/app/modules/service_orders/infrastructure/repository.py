"""
Service Orders Module — Infrastructure: Repository.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.clients.infrastructure.models import ClientModel, PatientModel
from app.modules.service_orders.domain.entities import (
    Appointment,
    AppointmentStatus,
    OrderStatus,
    ServiceOrder,
)
from app.modules.service_orders.infrastructure.models import (
    AppointmentModel,
    OrderStatusHistoryModel,
    ServiceOrderModel,
)


class SqlAlchemyOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, order_id: UUID) -> ServiceOrder | None:
        stmt = select(ServiceOrderModel).where(
            and_(ServiceOrderModel.id == order_id, ServiceOrderModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def save(self, order: ServiceOrder, *, is_new: bool = False) -> ServiceOrder:
        if is_new:
            model = ServiceOrderModel(
                organization_id=order.organization_id,
                client_id=order.client_id,
                patient_id=order.patient_id,
                service_category_id=order.service_category_id,
                service_id=order.service_id,
                service_type_id=order.service_type_id,
                level=order.level,
                status=order.status.value,
                total=order.total,
                voucher_type=order.voucher_type,
                address=order.address,
                address_reference=order.address_reference,
                latitude=order.latitude,
                longitude=order.longitude,
                origin=order.origin,
                notes=order.notes,
                substance_id=order.substance_id,
                frequency=order.frequency,
                created_by=order.created_by,
            )
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)
            return self._to_domain(model)
        else:
            from sqlalchemy import update as sa_update

            stmt = (
                sa_update(ServiceOrderModel)
                .where(ServiceOrderModel.id == order.id)
                .values(
                    status=order.status.value,
                    total=order.total,
                    notes=order.notes,
                    cancelled_reason=order.cancelled_reason,
                    cancelled_at=order.cancelled_at,
                    cancelled_by=order.cancelled_by,
                )
            )
            await self._session.execute(stmt)
            await self._session.flush()
            return await self.get_by_id(order.id)  # type: ignore

    async def list_all(
        self,
        organization_id: UUID,
        *,
        status: str | None = None,
        client_id: UUID | None = None,
        staff_id: UUID | None = None,
        order_number: int | None = None,
        patient_id: UUID | None = None,
        search: str | None = None,
        service_category_id: UUID | None = None,
        service_id: UUID | None = None,
        service_type_id: UUID | None = None,
        level: str | None = None,
        origin: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ServiceOrder], int]:
        filters = [
            ServiceOrderModel.organization_id == organization_id,
            ServiceOrderModel.deleted_at.is_(None),
        ]
        if status:
            filters.append(ServiceOrderModel.status == status)
        if client_id:
            filters.append(ServiceOrderModel.client_id == client_id)
        if staff_id:
            filters.append(
                exists().where(
                    and_(
                        AppointmentModel.order_id == ServiceOrderModel.id,
                        AppointmentModel.staff_id == staff_id,
                    )
                )
            )
        if order_number:
            filters.append(ServiceOrderModel.order_number == order_number)
        if patient_id:
            filters.append(ServiceOrderModel.patient_id == patient_id)
        if service_category_id:
            filters.append(ServiceOrderModel.service_category_id == service_category_id)
        if service_id:
            filters.append(ServiceOrderModel.service_id == service_id)
        if service_type_id:
            filters.append(ServiceOrderModel.service_type_id == service_type_id)
        if level:
            filters.append(ServiceOrderModel.level == level)
        if origin:
            filters.append(ServiceOrderModel.origin == origin)
        if date_from:
            filters.append(ServiceOrderModel.created_at >= date_from)
        if date_to:
            filters.append(ServiceOrderModel.created_at <= date_to)

        base_query = select(ServiceOrderModel)
        count_query = select(func.count()).select_from(ServiceOrderModel)

        if search:
            like = f"%{search}%"
            base_query = base_query.join(
                ClientModel, ClientModel.id == ServiceOrderModel.client_id
            ).join(PatientModel, PatientModel.id == ServiceOrderModel.patient_id)
            count_query = count_query.join(
                ClientModel, ClientModel.id == ServiceOrderModel.client_id
            ).join(PatientModel, PatientModel.id == ServiceOrderModel.patient_id)
            filters.append(
                or_(
                    ClientModel.first_name.ilike(like),
                    ClientModel.last_name.ilike(like),
                    ClientModel.business_name.ilike(like),
                    PatientModel.first_name.ilike(like),
                    PatientModel.last_name.ilike(like),
                )
            )

        count_stmt = count_query.where(*filters)
        total = (await self._session.execute(count_stmt)).scalar() or 0

        stmt = (
            base_query.where(*filters)
            .order_by(ServiceOrderModel.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()], total

    async def record_status_change(
        self,
        order_id: UUID,
        previous: OrderStatus | None,
        new: OrderStatus,
        changed_by: UUID | None,
        reason: str | None = None,
    ) -> None:
        history = OrderStatusHistoryModel(
            order_id=order_id,
            previous_status=previous.value if previous else None,
            new_status=new.value,
            changed_by=changed_by,
            reason=reason,
        )
        self._session.add(history)
        await self._session.flush()

    async def get_status_history(self, order_id: UUID) -> list[dict]:
        stmt = (
            select(OrderStatusHistoryModel)
            .where(OrderStatusHistoryModel.order_id == order_id)
            .order_by(OrderStatusHistoryModel.created_at)
        )
        result = await self._session.execute(stmt)
        return [
            {
                "previous_status": h.previous_status,
                "new_status": h.new_status,
                "changed_by": str(h.changed_by) if h.changed_by else None,
                "reason": h.reason,
                "created_at": h.created_at.isoformat(),
            }
            for h in result.scalars().all()
        ]

    async def add_appointment(self, appt: Appointment) -> Appointment:
        model = AppointmentModel(
            order_id=appt.order_id,
            staff_id=appt.staff_id,
            service_type_id=appt.service_type_id,
            scheduled_at=appt.scheduled_at,
            price=appt.price,
            status=appt.status.value,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return self._appt_to_domain(model)

    async def get_appointment_by_id(self, appt_id: UUID) -> Appointment | None:
        model = await self._session.get(AppointmentModel, appt_id)
        return self._appt_to_domain(model) if model else None

    async def update_appointment(self, appt_id: UUID, **kwargs) -> Appointment | None:
        model = await self._session.get(AppointmentModel, appt_id)
        if model is None:
            return None
        for key, value in kwargs.items():
            if hasattr(model, key) and value is not None:
                setattr(model, key, value)
        await self._session.flush()
        return self._appt_to_domain(model)

    def _to_domain(self, model: ServiceOrderModel) -> ServiceOrder:
        appointments = [self._appt_to_domain(a) for a in (model.appointments or [])]
        return ServiceOrder(
            id=model.id,
            organization_id=model.organization_id,
            order_number=model.order_number,
            client_id=model.client_id,
            patient_id=model.patient_id,
            service_category_id=model.service_category_id,
            service_id=model.service_id,
            service_type_id=model.service_type_id,
            level=model.level,
            status=OrderStatus(model.status),
            total=float(model.total),
            voucher_type=model.voucher_type,
            address=model.address,
            address_reference=model.address_reference,
            latitude=float(model.latitude) if model.latitude else None,
            longitude=float(model.longitude) if model.longitude else None,
            origin=model.origin,
            notes=model.notes,
            substance_id=model.substance_id,
            frequency=model.frequency,
            cancelled_reason=model.cancelled_reason,
            cancelled_at=model.cancelled_at,
            cancelled_by=model.cancelled_by,
            created_by=model.created_by,
            created_at=model.created_at,
            updated_at=model.updated_at,
            appointments=appointments,
        )

    def _appt_to_domain(self, model: AppointmentModel) -> Appointment:
        return Appointment(
            id=model.id,
            order_id=model.order_id,
            staff_id=model.staff_id,
            service_type_id=model.service_type_id,
            scheduled_at=model.scheduled_at,
            price=float(model.price),
            status=AppointmentStatus(model.status),
            check_in_at=model.check_in_at,
            check_out_at=model.check_out_at,
            rating=model.rating,
            rating_comment=model.rating_comment,
        )
