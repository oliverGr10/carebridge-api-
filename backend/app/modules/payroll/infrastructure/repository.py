"""
Payroll Module — Infrastructure: Repository.

Solo persistencia (get/create período, get/upsert línea de planilla). El
cálculo a partir de jornadas/feriados/tarifas/procedimientos vive en el router,
igual que otras reglas de negocio del proyecto (p.ej. máquina de estados de
Órdenes en su propio módulo).
"""

from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payroll.domain.entities import PayrollEntry, PayrollPeriod
from app.modules.payroll.domain.ports import PayrollRepository
from app.modules.payroll.infrastructure.models import PayrollEntryModel, PayrollPeriodModel


class SqlAlchemyPayrollRepository(PayrollRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_or_create_period(
        self, organization_id: UUID, *, year: int, month: int
    ) -> PayrollPeriod:
        stmt = select(PayrollPeriodModel).where(
            and_(
                PayrollPeriodModel.organization_id == organization_id,
                PayrollPeriodModel.year == year,
                PayrollPeriodModel.month == month,
            )
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()

        if model is None:
            model = PayrollPeriodModel(organization_id=organization_id, year=year, month=month)
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)

        return self._period_to_domain(model)

    async def list_periods(self, organization_id: UUID) -> list[PayrollPeriod]:
        stmt = (
            select(PayrollPeriodModel)
            .where(PayrollPeriodModel.organization_id == organization_id)
            .order_by(PayrollPeriodModel.year.desc(), PayrollPeriodModel.month.desc())
        )
        result = await self._session.execute(stmt)
        return [self._period_to_domain(m) for m in result.scalars().all()]

    async def get_period_by_id(self, period_id: UUID) -> PayrollPeriod | None:
        stmt = select(PayrollPeriodModel).where(PayrollPeriodModel.id == period_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._period_to_domain(model) if model else None

    async def get_entry(self, period_id: UUID, staff_id: UUID) -> PayrollEntry | None:
        stmt = select(PayrollEntryModel).where(
            and_(PayrollEntryModel.period_id == period_id, PayrollEntryModel.staff_id == staff_id)
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._entry_to_domain(model) if model else None

    async def upsert_entry(self, entry: PayrollEntry) -> PayrollEntry:
        existing = await self.get_entry(entry.period_id, entry.staff_id)  # type: ignore[arg-type]

        if existing is not None:
            stmt = select(PayrollEntryModel).where(PayrollEntryModel.id == existing.id)
            result = await self._session.execute(stmt)
            model = result.scalar_one()
        else:
            model = PayrollEntryModel(period_id=entry.period_id, staff_id=entry.staff_id)
            self._session.add(model)

        model.total_shifts = entry.total_shifts
        model.sunday_shifts = entry.sunday_shifts
        model.holiday_shifts = entry.holiday_shifts
        model.procedures_count = entry.procedures_count
        model.extra_shifts = entry.extra_shifts
        model.discount_shifts = entry.discount_shifts
        model.gross_amount = entry.gross_amount
        model.deductions = entry.deductions
        model.net_amount = entry.net_amount
        model.regular_amount = entry.regular_amount
        model.sunday_amount = entry.sunday_amount
        model.holiday_amount = entry.holiday_amount
        model.procedures_amount = entry.procedures_amount
        if entry.notes is not None:
            model.notes = entry.notes

        await self._session.flush()
        await self._session.refresh(model)
        return self._entry_to_domain(model)

    async def update_entry_overrides(
        self,
        entry_id: UUID,
        *,
        extra_shifts: int | None,
        discount_shifts: int | None,
        notes: str | None,
    ) -> PayrollEntry:
        stmt = select(PayrollEntryModel).where(PayrollEntryModel.id == entry_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one()

        if extra_shifts is not None:
            model.extra_shifts = extra_shifts
        if discount_shifts is not None:
            model.discount_shifts = discount_shifts
        if notes is not None:
            model.notes = notes

        await self._session.flush()
        await self._session.refresh(model)
        return self._entry_to_domain(model)

    def _period_to_domain(self, model: PayrollPeriodModel) -> PayrollPeriod:
        return PayrollPeriod(
            id=model.id,
            organization_id=model.organization_id,
            year=model.year,
            month=model.month,
            is_closed=model.is_closed,
            closed_at=model.closed_at,
            created_at=model.created_at,
        )

    def _entry_to_domain(self, model: PayrollEntryModel) -> PayrollEntry:
        return PayrollEntry(
            id=model.id,
            period_id=model.period_id,
            staff_id=model.staff_id,
            total_shifts=model.total_shifts,
            sunday_shifts=model.sunday_shifts,
            holiday_shifts=model.holiday_shifts,
            procedures_count=model.procedures_count,
            extra_shifts=model.extra_shifts,
            discount_shifts=model.discount_shifts,
            gross_amount=float(model.gross_amount),
            deductions=float(model.deductions),
            net_amount=float(model.net_amount),
            regular_amount=float(model.regular_amount),
            sunday_amount=float(model.sunday_amount),
            holiday_amount=float(model.holiday_amount),
            procedures_amount=float(model.procedures_amount),
            notes=model.notes,
            calculated_at=model.calculated_at,
        )
