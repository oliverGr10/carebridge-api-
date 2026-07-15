"""
Holidays Module — API Router.

Endpoints:
  GET    /api/v1/holidays          → Listar feriados (por año)
  POST   /api/v1/holidays          → Crear feriado
  PATCH  /api/v1/holidays/{id}     → Actualizar feriado
  DELETE /api/v1/holidays/{id}     → Eliminar feriado
"""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, extract, select

from app.api.dependencies import CurrentAdminId, DbSession, PermissionChecker
from app.modules.holidays.infrastructure.models import HolidayModel
from app.shared.domain.exceptions import EntityNotFoundError

router = APIRouter(prefix="/holidays", tags=["Feriados"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


class HolidayRequest(BaseModel):
    date: date
    name: str = Field(max_length=255)
    percentage_client: float = Field(ge=0, le=200)
    percentage_staff: float = Field(ge=0, le=200)
    shift: str = Field(description="manana|tarde|noche|manana_tarde|manana_tarde_noche|...")
    is_active: bool = True


class HolidayResponse(BaseModel):
    id: UUID
    date: str
    name: str
    percentage_client: float
    percentage_staff: float
    shift: str
    is_active: bool


@router.get(
    "",
    response_model=list[HolidayResponse],
    summary="Listar feriados",
    description="Lista feriados por año. Default: año actual.",
    dependencies=[Depends(PermissionChecker("feriados", "view"))],
)
async def list_holidays(
    session: DbSession,
    year: int = Query(default=2026, description="Año a consultar"),
) -> list[HolidayResponse]:
    stmt = (
        select(HolidayModel)
        .where(
            and_(
                HolidayModel.organization_id == DEFAULT_ORG,
                extract("year", HolidayModel.date) == year,
            )
        )
        .order_by(HolidayModel.date)
    )
    result = await session.execute(stmt)
    return [_to_response(m) for m in result.scalars().all()]


@router.post(
    "",
    response_model=HolidayResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear feriado",
    description=(
        "Crea un feriado con porcentajes separados para cliente y personal.\n"
        "Corrige Bug #7: una sola fuente de verdad."
    ),
    dependencies=[Depends(PermissionChecker("feriados", "create"))],
)
async def create_holiday(
    body: HolidayRequest,
    admin_id: CurrentAdminId,
    session: DbSession,
) -> HolidayResponse:
    model = HolidayModel(
        organization_id=DEFAULT_ORG,
        date=body.date,
        name=body.name,
        percentage_client=body.percentage_client,
        percentage_staff=body.percentage_staff,
        shift=body.shift,
        is_active=body.is_active,
        created_by=admin_id,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return _to_response(model)


@router.patch(
    "/{holiday_id}",
    response_model=HolidayResponse,
    summary="Actualizar feriado",
    dependencies=[Depends(PermissionChecker("feriados", "edit"))],
)
async def update_holiday(
    holiday_id: UUID,
    body: HolidayRequest,
    session: DbSession,
) -> HolidayResponse:
    model = await session.get(HolidayModel, holiday_id)
    if model is None:
        raise EntityNotFoundError("Holiday", str(holiday_id))
    model.date = body.date
    model.name = body.name
    model.percentage_client = body.percentage_client
    model.percentage_staff = body.percentage_staff
    model.shift = body.shift
    model.is_active = body.is_active
    await session.flush()
    return _to_response(model)


@router.delete(
    "/{holiday_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar feriado",
    dependencies=[Depends(PermissionChecker("feriados", "delete"))],
)
async def delete_holiday(holiday_id: UUID, session: DbSession) -> None:
    model = await session.get(HolidayModel, holiday_id)
    if model is None:
        raise EntityNotFoundError("Holiday", str(holiday_id))
    await session.delete(model)
    await session.flush()



def _to_response(m: HolidayModel) -> HolidayResponse:
    return HolidayResponse(
        id=m.id,
        date=m.date.isoformat(),
        name=m.name,
        percentage_client=float(m.percentage_client),
        percentage_staff=float(m.percentage_staff),
        shift=m.shift,
        is_active=m.is_active,
    )
