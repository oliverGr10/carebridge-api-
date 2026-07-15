"""
Staff Module — Infrastructure: Repository.
"""

import calendar
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.staff.domain.entities import (
    Profession,
    ServiceLevel,
    ShiftType,
    Staff,
    StaffAvailability,
    StaffBankAccount,
    StaffProcedureRate,
    StaffRate,
    StaffShift,
)
from app.modules.staff.domain.ports import (
    StaffAvailabilityRepository,
    StaffRepository,
    StaffShiftRepository,
)
from app.modules.staff.infrastructure.models import (
    StaffAvailabilityModel,
    StaffBankAccountModel,
    StaffModel,
    StaffProcedureRateModel,
    StaffRateModel,
    StaffShiftModel,
)


class SqlAlchemyStaffRepository(StaffRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, staff_id: UUID) -> Staff | None:
        stmt = select(StaffModel).where(
            and_(StaffModel.id == staff_id, StaffModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def get_by_email(self, email: str, organization_id: UUID) -> Staff | None:
        stmt = select(StaffModel).where(
            and_(
                StaffModel.email == email,
                StaffModel.organization_id == organization_id,
                StaffModel.deleted_at.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def get_by_document_number(
        self, document_number: str, organization_id: UUID
    ) -> Staff | None:
        stmt = select(StaffModel).where(
            and_(
                StaffModel.document_number == document_number,
                StaffModel.organization_id == organization_id,
                StaffModel.deleted_at.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def save(self, staff: Staff, *, is_new: bool = False) -> Staff:
        if is_new:
            model = self._to_model(staff)
            self._session.add(model)
            await self._session.flush()
            new_id = model.id
            self._session.expire(model)
            return await self.get_by_id(new_id)  # type: ignore
        else:
            from sqlalchemy import update as sa_update

            stmt = (
                sa_update(StaffModel)
                .where(StaffModel.id == staff.id)
                .values(
                    profession=staff.profession.value,
                    first_name=staff.first_name,
                    last_name=staff.last_name,
                    document_type=staff.document_type,
                    document_number=staff.document_number,
                    address=staff.address,
                    address_reference=staff.address_reference,
                    gender=staff.gender,
                    birth_date=staff.birth_date,
                    phone=staff.phone,
                    email=staff.email,
                    work_experience=staff.work_experience,
                    education=staff.education,
                    cv_file_url=staff.cv_file_url,
                    levels=[lv.value for lv in staff.levels],
                    is_active=staff.is_active,
                )
            )
            await self._session.execute(stmt)
            await self._session.flush()
            return await self.get_by_id(staff.id)  # type: ignore

    async def delete(self, staff_id: UUID) -> None:
        stmt = select(StaffModel).where(StaffModel.id == staff_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    async def update_photo(self, staff_id: UUID, photo_url: str | None) -> None:
        """Update aislado de `photo_url` — no pasa por `save()` a propósito,
        para que la subida de foto (`POST /me/profile/photo`) sea independiente
        del resto de campos del perfil."""
        from sqlalchemy import update as sa_update

        stmt = sa_update(StaffModel).where(StaffModel.id == staff_id).values(photo_url=photo_url)
        await self._session.execute(stmt)
        await self._session.flush()

    async def save_bank_account(
        self, staff_id: UUID, *, bank_name: str, account_number: str, cci: str | None
    ) -> Staff:
        import base64

        # Placeholder reversible: pendiente cifrado real (Fernet/KMS), ver ESTADO_PROYECTO.md.
        account_encrypted = base64.b64encode(account_number.encode()).decode()
        cci_encrypted = base64.b64encode(cci.encode()).decode() if cci else None

        stmt = select(StaffBankAccountModel).where(StaffBankAccountModel.staff_id == staff_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()

        if model is None:
            model = StaffBankAccountModel(staff_id=staff_id)
            self._session.add(model)

        model.bank_name = bank_name
        model.account_number_encrypted = account_encrypted
        model.account_number_last4 = account_number[-4:]
        model.cci_encrypted = cci_encrypted
        model.cci_last4 = cci[-4:] if cci else None

        await self._session.flush()
        return await self.get_by_id(staff_id)  # type: ignore

    async def save_rate(
        self,
        staff_id: UUID,
        *,
        hourly_rate: float,
        shift_rate: float,
        sunday_surcharge_percent: float,
        created_by: UUID | None = None,
    ) -> Staff:
        today = date.today()

        # Cierra la tarifa vigente (versionado histórico, no se sobreescribe).
        stmt = select(StaffRateModel).where(
            and_(StaffRateModel.staff_id == staff_id, StaffRateModel.effective_until.is_(None))
        )
        result = await self._session.execute(stmt)
        current = result.scalar_one_or_none()

        if current is not None and current.effective_from == today:
            # Ya se cambió hoy: corrige en el sitio en vez de crear una fila
            # histórica de vigencia "0 días" con la misma effective_from.
            current.hourly_rate = hourly_rate
            current.shift_rate = shift_rate
            current.sunday_surcharge_percent = sunday_surcharge_percent
            current.created_by = created_by
        else:
            if current is not None:
                current.effective_until = today
            self._session.add(
                StaffRateModel(
                    staff_id=staff_id,
                    hourly_rate=hourly_rate,
                    shift_rate=shift_rate,
                    sunday_surcharge_percent=sunday_surcharge_percent,
                    effective_from=today,
                    created_by=created_by,
                )
            )
        await self._session.flush()
        return await self.get_by_id(staff_id)  # type: ignore

    async def list_procedure_rates(self, staff_id: UUID) -> list[StaffProcedureRate]:
        stmt = select(StaffProcedureRateModel).where(
            and_(
                StaffProcedureRateModel.staff_id == staff_id,
                StaffProcedureRateModel.effective_until.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        return [
            StaffProcedureRate(
                id=m.id,
                staff_id=m.staff_id,
                service_type_id=m.service_type_id,
                rate=float(m.rate),
                effective_from=m.effective_from,
                effective_until=m.effective_until,
            )
            for m in result.scalars().all()
        ]

    async def save_procedure_rate(
        self, staff_id: UUID, *, service_type_id: UUID, rate: float
    ) -> StaffProcedureRate:
        today = date.today()

        stmt = select(StaffProcedureRateModel).where(
            and_(
                StaffProcedureRateModel.staff_id == staff_id,
                StaffProcedureRateModel.service_type_id == service_type_id,
                StaffProcedureRateModel.effective_until.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        current = result.scalar_one_or_none()

        if current is not None and current.effective_from == today:
            # Ya se cambió hoy: se corrige en el sitio (evita violar el UNIQUE
            # (staff_id, service_type_id, effective_from) con dos filas del mismo día).
            current.rate = rate
            model = current
        else:
            if current is not None:
                current.effective_until = today
            model = StaffProcedureRateModel(
                staff_id=staff_id,
                service_type_id=service_type_id,
                rate=rate,
                effective_from=today,
            )
            self._session.add(model)

        await self._session.flush()
        await self._session.refresh(model)
        return StaffProcedureRate(
            id=model.id,
            staff_id=model.staff_id,
            service_type_id=model.service_type_id,
            rate=float(model.rate),
            effective_from=model.effective_from,
            effective_until=model.effective_until,
        )

    async def list_all(
        self,
        organization_id: UUID,
        *,
        profession: str | None = None,
        search: str | None = None,
        is_active: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Staff], int]:
        filters = [
            StaffModel.organization_id == organization_id,
            StaffModel.deleted_at.is_(None),
        ]
        if profession:
            filters.append(StaffModel.profession == profession)
        if is_active is not None:
            filters.append(StaffModel.is_active == is_active)
        if search:
            like = f"%{search}%"
            filters.append(
                or_(
                    StaffModel.first_name.ilike(like),
                    StaffModel.last_name.ilike(like),
                    StaffModel.email.ilike(like),
                    StaffModel.document_number.ilike(like),
                )
            )

        count_stmt = select(func.count()).select_from(StaffModel).where(*filters)
        total = (await self._session.execute(count_stmt)).scalar() or 0

        stmt = (
            select(StaffModel)
            .where(*filters)
            .order_by(StaffModel.first_name)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()], total

    def _to_domain(self, model: StaffModel) -> Staff:
        bank = None
        if model.bank_account:
            b = model.bank_account
            bank = StaffBankAccount(
                id=b.id,
                staff_id=b.staff_id,
                bank_name=b.bank_name,
                account_number_encrypted=b.account_number_encrypted,
                account_number_last4=b.account_number_last4,
                cci_encrypted=b.cci_encrypted,
                cci_last4=b.cci_last4,
            )

        current_rate = None
        if model.rates:
            # La tarifa vigente: effective_until IS NULL o la más reciente
            active = [r for r in model.rates if r.effective_until is None]
            if active:
                r = active[0]
                current_rate = StaffRate(
                    id=r.id,
                    staff_id=r.staff_id,
                    hourly_rate=float(r.hourly_rate),
                    shift_rate=float(r.shift_rate),
                    sunday_surcharge_percent=float(r.sunday_surcharge_percent),
                    effective_from=r.effective_from,
                    effective_until=r.effective_until,
                )

        return Staff(
            id=model.id,
            organization_id=model.organization_id,
            profession=Profession(model.profession),
            document_type=model.document_type,
            document_number=model.document_number,
            first_name=model.first_name,
            last_name=model.last_name,
            address=model.address,
            address_reference=model.address_reference,
            gender=model.gender,
            birth_date=model.birth_date,
            phone=model.phone,
            email=model.email,
            password_hash=model.password_hash,
            work_experience=model.work_experience,
            education=model.education,
            cv_file_url=model.cv_file_url,
            photo_url=model.photo_url,
            levels=[ServiceLevel(lv) for lv in model.levels],
            origin=model.origin,
            is_active=model.is_active,
            consent_given=model.consent_given,
            created_by=model.created_by,
            created_at=model.created_at,
            updated_at=model.updated_at,
            bank_account=bank,
            current_rate=current_rate,
        )

    def _to_model(self, staff: Staff) -> StaffModel:
        from uuid import uuid4

        return StaffModel(
            id=uuid4(),  # Generate in Python to know ID without refresh
            organization_id=staff.organization_id,
            profession=staff.profession.value,
            document_type=staff.document_type,
            document_number=staff.document_number,
            first_name=staff.first_name,
            last_name=staff.last_name,
            address=staff.address,
            address_reference=staff.address_reference,
            gender=staff.gender,
            birth_date=staff.birth_date,
            phone=staff.phone,
            email=staff.email,
            password_hash=staff.password_hash,
            work_experience=staff.work_experience,
            education=staff.education,
            cv_file_url=staff.cv_file_url,
            levels=[lv.value for lv in staff.levels],
            origin=staff.origin,
            is_active=staff.is_active,
            consent_given=staff.consent_given,
            created_by=staff.created_by,
        )


class SqlAlchemyShiftRepository(StaffShiftRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_by_staff(
        self, staff_id: UUID, date_from: date | None = None, date_to: date | None = None
    ) -> list[StaffShift]:
        filters = [StaffShiftModel.staff_id == staff_id]
        if date_from:
            filters.append(StaffShiftModel.date >= date_from)
        if date_to:
            filters.append(StaffShiftModel.date <= date_to)

        stmt = select(StaffShiftModel).where(*filters).order_by(StaffShiftModel.date)
        result = await self._session.execute(stmt)
        return [
            StaffShift(
                id=m.id,
                staff_id=m.staff_id,
                client_id=m.client_id,
                date=m.date,
                shift=ShiftType(m.shift),
                appointment_id=m.appointment_id,
            )
            for m in result.scalars().all()
        ]

    async def save(self, shift: StaffShift) -> StaffShift:
        model = StaffShiftModel(
            staff_id=shift.staff_id,
            client_id=shift.client_id,
            date=shift.date,
            shift=shift.shift.value,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        shift.id = model.id
        return shift

    async def delete(self, shift_id: UUID) -> None:
        stmt = select(StaffShiftModel).where(StaffShiftModel.id == shift_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            await self._session.delete(model)
            await self._session.flush()

    async def sync_from_appointment(
        self,
        appointment_id: UUID,
        *,
        staff_id: UUID,
        client_id: UUID | None,
        shift_date: date,
        shift: ShiftType,
    ) -> None:
        """
        Crea o actualiza la Jornada ligada a una cita (upsert por appointment_id).

        Mantiene sincronizados Personal → Jornadas y Reportes/Planilla (que leen
        staff_shifts directamente) cuando se asigna/reasigna personal a una Orden.
        """
        stmt = select(StaffShiftModel).where(StaffShiftModel.appointment_id == appointment_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()

        if model is None:
            model = StaffShiftModel(appointment_id=appointment_id)
            self._session.add(model)

        model.staff_id = staff_id
        model.client_id = client_id
        model.date = shift_date
        model.shift = shift.value
        await self._session.flush()

    async def delete_by_appointment(self, appointment_id: UUID) -> None:
        stmt = select(StaffShiftModel).where(StaffShiftModel.appointment_id == appointment_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            await self._session.delete(model)
            await self._session.flush()


class SqlAlchemyStaffAvailabilityRepository(StaffAvailabilityRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_by_staff(
        self, staff_id: UUID, year: int, month: int
    ) -> list[StaffAvailability]:
        start = date(year, month, 1)
        end = date(year, month, calendar.monthrange(year, month)[1])
        stmt = (
            select(StaffAvailabilityModel)
            .where(
                and_(
                    StaffAvailabilityModel.staff_id == staff_id,
                    StaffAvailabilityModel.date >= start,
                    StaffAvailabilityModel.date <= end,
                )
            )
            .order_by(StaffAvailabilityModel.date)
        )
        result = await self._session.execute(stmt)
        return [
            StaffAvailability(
                id=m.id, staff_id=m.staff_id, date=m.date, shift=ShiftType(m.shift)
            )
            for m in result.scalars().all()
        ]

    async def upsert(self, availability: StaffAvailability) -> StaffAvailability:
        stmt = select(StaffAvailabilityModel).where(
            and_(
                StaffAvailabilityModel.staff_id == availability.staff_id,
                StaffAvailabilityModel.date == availability.date,
            )
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()

        if model is None:
            model = StaffAvailabilityModel(
                staff_id=availability.staff_id,
                date=availability.date,
                shift=availability.shift.value,
            )
            self._session.add(model)
        else:
            model.shift = availability.shift.value

        await self._session.flush()
        await self._session.refresh(model)
        return StaffAvailability(
            id=model.id, staff_id=model.staff_id, date=model.date, shift=ShiftType(model.shift)
        )

    async def delete(self, availability_id: UUID) -> None:
        stmt = select(StaffAvailabilityModel).where(StaffAvailabilityModel.id == availability_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            await self._session.delete(model)
            await self._session.flush()
