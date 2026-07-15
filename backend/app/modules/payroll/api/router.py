"""
Payroll Module — API Router (Personal → Ver Planilla).

Endpoints:
  GET    /api/v1/payroll/periods            → Listar períodos (año/mes)
  POST   /api/v1/payroll/periods            → Crear/abrir un período
  GET    /api/v1/payroll/staff/{id}         → Ver planilla (?year=&month=) — solo lectura
  POST   /api/v1/payroll/staff/{id}/calculate → Calcular y GUARDAR (acción explícita)
  PATCH  /api/v1/payroll/entries/{id}       → Ajustar jornadas extra/descuento y observaciones
  GET    /api/v1/me/payroll                 → Mi planilla (personal, app móvil) — solo lectura

No existe un módulo de permisos "planilla" dedicado (ver seed de `modules` en
database_schema.sql): en el sistema original "Ver Planilla" es una sub-pantalla
de Personal, así que se gatea con el permiso `personal`.
"""

import calendar
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentPrincipal, DbSession, PermissionChecker
from app.modules.catalog.infrastructure.models import ServiceTypeModel
from app.modules.holidays.infrastructure.models import HolidayModel
from app.modules.payroll.domain.entities import PayrollEntry
from app.modules.payroll.infrastructure.models import PayrollPeriodModel
from app.modules.payroll.infrastructure.repository import SqlAlchemyPayrollRepository
from app.modules.service_orders.infrastructure.models import AppointmentModel
from app.modules.staff.infrastructure.models import (
    StaffProcedureRateModel,
    StaffRateModel,
    StaffShiftModel,
)
from app.modules.staff.infrastructure.repository import SqlAlchemyStaffRepository
from app.shared.domain.exceptions import EntityNotFoundError, ErrorCode
from app.shared.timezone import lima_day_bounds_utc

router = APIRouter(prefix="/payroll", tags=["Planilla"])

# Sin prefijo — ruta `/me/payroll` literal (convención del proyecto, ver
# app/modules/mobile_auth/api/router.py). Registrado aparte en v1/router.py.
me_router = APIRouter(tags=["Planilla"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


# ============================================================
# SCHEMAS
# ============================================================


class CreatePeriodRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class PayrollPeriodResponse(BaseModel):
    id: UUID | None = None
    year: int
    month: int
    is_closed: bool


class PayrollEntryResponse(BaseModel):
    id: UUID | None = None
    period: PayrollPeriodResponse
    staff_id: UUID
    total_shifts: int
    sunday_shifts: int
    holiday_shifts: int
    procedures_count: int
    extra_shifts: int
    discount_shifts: int
    gross_amount: float
    deductions: float
    net_amount: float
    regular_amount: float
    sunday_amount: float
    holiday_amount: float
    procedures_amount: float
    notes: str | None = None


class UpdatePayrollEntryRequest(BaseModel):
    extra_shifts: int | None = Field(default=None, ge=0)
    discount_shifts: int | None = Field(default=None, ge=0)
    notes: str | None = None


# ============================================================
# ENDPOINTS
# ============================================================


@router.get(
    "/periods",
    response_model=list[PayrollPeriodResponse],
    summary="Listar períodos de planilla",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_periods(session: DbSession) -> list[PayrollPeriodResponse]:
    repo = SqlAlchemyPayrollRepository(session)
    periods = await repo.list_periods(DEFAULT_ORG)
    return [
        PayrollPeriodResponse(id=p.id, year=p.year, month=p.month, is_closed=p.is_closed)  # type: ignore[arg-type]
        for p in periods
    ]


@router.post(
    "/periods",
    response_model=PayrollPeriodResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear/abrir un período de planilla",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def create_period(body: CreatePeriodRequest, session: DbSession) -> PayrollPeriodResponse:
    repo = SqlAlchemyPayrollRepository(session)
    period = await repo.get_or_create_period(DEFAULT_ORG, year=body.year, month=body.month)
    return PayrollPeriodResponse(
        id=period.id, year=period.year, month=period.month, is_closed=period.is_closed  # type: ignore[arg-type]
    )


@router.get(
    "/staff/{staff_id}",
    response_model=PayrollEntryResponse,
    summary="Ver planilla de un trabajador (Personal → Ver Planilla) — solo lectura",
    description=(
        "Calcula la planilla del mes a partir de sus Jornadas, Feriados, "
        "Tarifa base y Procedimientos completados, **sin persistir nada**. "
        "Si ya existe una entrada calculada (`POST .../calculate`), se "
        "muestran también sus ajustes manuales (extra_shifts/discount_shifts); "
        "si no, se calcula al vuelo con esos ajustes en 0 y `id`/`period.id` "
        "en null.\n\n"
        "**Bug de auditoría corregido:** antes este GET escribía en cada "
        "llamada (creaba el período si no existía y hacía upsert de la "
        "entrada) — un simple refresh de pantalla generaba escrituras. Ahora "
        "el cálculo persistente vive en `POST /payroll/staff/{id}/calculate`, "
        "una acción explícita del admin."
    ),
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def get_staff_payroll(
    staff_id: UUID,
    session: DbSession,
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
) -> PayrollEntryResponse:
    staff_repo = SqlAlchemyStaffRepository(session)
    staff = await staff_repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    return await _read_only_payroll(session, staff_id, year, month)


@router.post(
    "/staff/{staff_id}/calculate",
    response_model=PayrollEntryResponse,
    summary="Calcular y guardar la planilla de un trabajador (acción explícita)",
    description=(
        "Recalcula la planilla del mes y **persiste** el resultado (crea el "
        "período si no existe, hace upsert de la entrada) — la acción que "
        "antes disparaba silenciosamente `GET /payroll/staff/{id}`. Los "
        "ajustes manuales previos (extra_shifts/discount_shifts/notes) se "
        "conservan entre recálculos."
    ),
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def calculate_staff_payroll(
    staff_id: UUID,
    session: DbSession,
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
) -> PayrollEntryResponse:
    staff_repo = SqlAlchemyStaffRepository(session)
    staff = await staff_repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    payroll_repo = SqlAlchemyPayrollRepository(session)
    period = await payroll_repo.get_or_create_period(DEFAULT_ORG, year=year, month=month)
    existing = await payroll_repo.get_entry(period.id, staff_id)  # type: ignore[arg-type]

    entry = await _calculate_entry(session, staff_id, period.id, year, month, existing)  # type: ignore[arg-type]
    saved = await payroll_repo.upsert_entry(entry)

    return _entry_response(
        saved,
        PayrollPeriodResponse(
            id=period.id, year=period.year, month=period.month, is_closed=period.is_closed  # type: ignore[arg-type]
        ),
    )


@me_router.get(
    "/me/payroll",
    response_model=PayrollEntryResponse,
    summary="Mi planilla (personal, app móvil — solo lectura)",
    description=(
        "Calcula la planilla del mes sin persistir nada — a diferencia de "
        "`GET /payroll/staff/{id}` (admin), que escribe en cada GET (crea el "
        "período si no existe y hace upsert de la entrada). Si el admin ya "
        "generó una entrada para el período, se muestran también sus ajustes "
        "manuales (extra_shifts/discount_shifts); si no, se calcula al vuelo "
        "con esos ajustes en 0 y `id`/`period.id` en null (nada que mostrar "
        "todavía porque nunca se guardó)."
    ),
)
async def get_my_payroll(
    principal: CurrentPrincipal,
    session: DbSession,
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
) -> PayrollEntryResponse:
    if principal.role != "staff":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ErrorCode.FORBIDDEN, "message": "Solo disponible para personal"},
        )

    return await _read_only_payroll(session, principal.id, year, month)


@router.patch(
    "/entries/{entry_id}",
    response_model=PayrollEntryResponse,
    summary="Ajustar jornadas extra/descuento y observaciones",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def update_payroll_entry(
    entry_id: UUID, body: UpdatePayrollEntryRequest, session: DbSession
) -> PayrollEntryResponse:
    payroll_repo = SqlAlchemyPayrollRepository(session)

    saved = await payroll_repo.update_entry_overrides(
        entry_id,
        extra_shifts=body.extra_shifts,
        discount_shifts=body.discount_shifts,
        notes=body.notes,
    )
    period = await payroll_repo.get_period_by_id(saved.period_id)  # type: ignore[arg-type]
    if period is None:
        raise EntityNotFoundError("PayrollPeriod", str(saved.period_id))

    # Los montos dependen de extra_shifts/discount_shifts: recalcular con la
    # tarifa vigente para que gross/net reflejen el ajuste manual.
    recalculated = await _calculate_entry(
        session, saved.staff_id, saved.period_id, period.year, period.month, saved  # type: ignore[arg-type]
    )
    saved = await payroll_repo.upsert_entry(recalculated)

    return _entry_response(
        saved,
        PayrollPeriodResponse(
            id=period.id, year=period.year, month=period.month, is_closed=period.is_closed  # type: ignore[arg-type]
        ),
    )


# ============================================================
# HELPERS
# ============================================================


def _entry_response(entry: PayrollEntry, period: PayrollPeriodResponse) -> PayrollEntryResponse:
    return PayrollEntryResponse(
        id=entry.id,
        period=period,
        staff_id=entry.staff_id,
        total_shifts=entry.total_shifts,
        sunday_shifts=entry.sunday_shifts,
        holiday_shifts=entry.holiday_shifts,
        procedures_count=entry.procedures_count,
        extra_shifts=entry.extra_shifts,
        discount_shifts=entry.discount_shifts,
        gross_amount=entry.gross_amount,
        deductions=entry.deductions,
        net_amount=entry.net_amount,
        regular_amount=entry.regular_amount,
        sunday_amount=entry.sunday_amount,
        holiday_amount=entry.holiday_amount,
        procedures_amount=entry.procedures_amount,
        notes=entry.notes,
    )


async def _read_only_payroll(
    session: AsyncSession, staff_id: UUID, year: int, month: int
) -> PayrollEntryResponse:
    """Calcula la planilla del mes sin persistir — compartido por
    `GET /payroll/staff/{id}` (admin) y `GET /me/payroll` (personal)."""
    period_result = await session.execute(
        select(PayrollPeriodModel).where(
            and_(
                PayrollPeriodModel.organization_id == DEFAULT_ORG,
                PayrollPeriodModel.year == year,
                PayrollPeriodModel.month == month,
            )
        )
    )
    period_model = period_result.scalar_one_or_none()

    payroll_repo = SqlAlchemyPayrollRepository(session)
    existing = None
    period_resp = PayrollPeriodResponse(id=None, year=year, month=month, is_closed=False)
    period_id = None
    if period_model is not None:
        existing = await payroll_repo.get_entry(period_model.id, staff_id)  # type: ignore[arg-type]
        period_resp = PayrollPeriodResponse(
            id=period_model.id,
            year=period_model.year,
            month=period_model.month,
            is_closed=period_model.is_closed,
        )
        period_id = period_model.id

    entry = await _calculate_entry(session, staff_id, period_id, year, month, existing)  # type: ignore[arg-type]
    return _entry_response(entry, period_resp)


async def _calculate_entry(
    session: AsyncSession,
    staff_id: UUID,
    period_id: UUID,
    year: int,
    month: int,
    existing: PayrollEntry | None,
) -> PayrollEntry:
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])

    # --- Tarifa base vigente ---
    rate_stmt = select(StaffRateModel).where(
        and_(StaffRateModel.staff_id == staff_id, StaffRateModel.effective_until.is_(None))
    )
    rate_model = (await session.execute(rate_stmt)).scalar_one_or_none()
    shift_rate = float(rate_model.shift_rate) if rate_model else 0.0
    sunday_surcharge_percent = float(rate_model.sunday_surcharge_percent) if rate_model else 0.0

    # --- Feriados del mes (nombre no usado aquí, solo fecha + % sobretasa personal) ---
    holidays_stmt = select(HolidayModel).where(
        and_(HolidayModel.date >= start, HolidayModel.date <= end, HolidayModel.is_active.is_(True))
    )
    holiday_rows = (await session.execute(holidays_stmt)).scalars()
    holidays = {h.date: float(h.percentage_staff) for h in holiday_rows}

    # --- Jornadas trabajadas del mes ---
    shifts_stmt = select(StaffShiftModel).where(
        and_(
            StaffShiftModel.staff_id == staff_id,
            StaffShiftModel.date >= start,
            StaffShiftModel.date <= end,
            StaffShiftModel.shift != "no_disponible",
        )
    )
    shift_dates = [m.date for m in (await session.execute(shifts_stmt)).scalars()]

    total_shifts = len(shift_dates)
    holiday_shifts = sum(1 for d in shift_dates if d in holidays)
    sunday_shifts = sum(1 for d in shift_dates if d.weekday() == 6 and d not in holidays)
    regular_shifts = total_shifts - holiday_shifts - sunday_shifts

    holiday_amount = sum(shift_rate * (1 + holidays[d] / 100) for d in shift_dates if d in holidays)
    sunday_amount = sunday_shifts * shift_rate * (1 + sunday_surcharge_percent / 100)
    regular_amount = regular_shifts * shift_rate

    # --- Procedimientos completados del mes (tarifa individual del trabajador) ---
    # Límites del mes en hora de Lima, no UTC directo — mismo contrato que
    # service_orders._shift_bucket (bug de auditoría corregido en Parte 4).
    period_start_dt, _ = lima_day_bounds_utc(start)
    _, period_end_dt = lima_day_bounds_utc(end)
    appt_stmt = select(AppointmentModel).where(
        and_(
            AppointmentModel.staff_id == staff_id,
            AppointmentModel.status == "completado",
            AppointmentModel.scheduled_at >= period_start_dt,
            AppointmentModel.scheduled_at <= period_end_dt,
            AppointmentModel.service_type_id.is_not(None),
        )
    )
    appointments = list((await session.execute(appt_stmt)).scalars())

    procedure_rates: dict[UUID, float] = {}
    service_type_prices: dict[UUID, float] = {}
    service_type_ids = {a.service_type_id for a in appointments}
    if service_type_ids:
        pr_stmt = select(StaffProcedureRateModel).where(
            and_(
                StaffProcedureRateModel.staff_id == staff_id,
                StaffProcedureRateModel.service_type_id.in_(service_type_ids),
                StaffProcedureRateModel.effective_until.is_(None),
            )
        )
        for pr in (await session.execute(pr_stmt)).scalars():
            procedure_rates[pr.service_type_id] = float(pr.rate)

        st_stmt = select(ServiceTypeModel).where(ServiceTypeModel.id.in_(service_type_ids))
        for st in (await session.execute(st_stmt)).scalars():
            service_type_prices[st.id] = float(st.price) if st.price else 0.0

    procedures_amount = 0.0
    for appt in appointments:
        procedures_amount += procedure_rates.get(
            appt.service_type_id, service_type_prices.get(appt.service_type_id, 0.0)
        )

    extra_shifts = existing.extra_shifts if existing else 0
    discount_shifts = existing.discount_shifts if existing else 0

    gross_amount = (
        regular_amount
        + sunday_amount
        + holiday_amount
        + procedures_amount
        + extra_shifts * shift_rate
    )
    deductions = discount_shifts * shift_rate
    net_amount = gross_amount - deductions

    return PayrollEntry(
        id=existing.id if existing else None,
        period_id=period_id,
        staff_id=staff_id,
        total_shifts=total_shifts,
        sunday_shifts=sunday_shifts,
        holiday_shifts=holiday_shifts,
        procedures_count=len(appointments),
        extra_shifts=extra_shifts,
        discount_shifts=discount_shifts,
        gross_amount=round(gross_amount, 2),
        deductions=round(deductions, 2),
        net_amount=round(net_amount, 2),
        regular_amount=round(regular_amount, 2),
        sunday_amount=round(sunday_amount, 2),
        holiday_amount=round(holiday_amount, 2),
        procedures_amount=round(procedures_amount, 2),
        notes=existing.notes if existing else None,
    )
