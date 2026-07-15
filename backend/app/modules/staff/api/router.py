"""
Staff Module — API Router.

Endpoints:
  GET    /api/v1/staff                    → Listar personal (filtros, paginación)
  POST   /api/v1/staff                    → Crear personal
  POST   /api/v1/staff/documents/cv       → Subir CV (retorna URL para usar en cv_url)
  GET    /api/v1/staff/{id}               → Ver personal (con cuenta bancaria y tarifa)
  PATCH  /api/v1/staff/{id}               → Actualizar personal
  DELETE /api/v1/staff/{id}               → Soft delete
  GET    /api/v1/staff/{id}/shifts        → Listar jornadas (asignadas por backoffice, con cliente)
  POST   /api/v1/staff/{id}/shifts        → Crear jornada
  DELETE /api/v1/staff/{id}/shifts/{sid}  → Eliminar jornada
  GET    /api/v1/staff/{id}/availability      → Listar disponibilidad declarada por el colaborador
  POST   /api/v1/staff/{id}/availability      → Declarar disponibilidad para una fecha
  DELETE /api/v1/staff/{id}/availability/{aid} → Eliminar una entrada de disponibilidad
  POST   /api/v1/staff/{id}/rate          → Configurar tarifa base (Config. → Jornadas)
  GET    /api/v1/staff/{id}/procedure-rates   → Listar tarifas por procedimiento
  POST   /api/v1/staff/{id}/procedure-rates   → Configurar tarifa por procedimiento
  GET    /api/v1/staff/shifts             → Calendario agregado de jornadas (todo el personal)
  GET    /api/v1/staff/availability       → Calendario agregado de disponibilidad (todo el personal)
  GET    /api/v1/me/shifts                → Mis jornadas asignadas (personal, app móvil)
  GET    /api/v1/me/availability          → Mi disponibilidad declarada (personal, app móvil)
  POST   /api/v1/me/availability          → Declarar mi disponibilidad
  DELETE /api/v1/me/availability/{id}     → Eliminar mi disponibilidad
"""

import secrets
from datetime import date
from uuid import UUID, uuid4

import bcrypt
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, select

from app.api.dependencies import CurrentAdminId, CurrentPrincipal, DbSession, PermissionChecker
from app.infrastructure.storage.supabase_storage import SupabaseStorage
from app.modules.accounts.infrastructure.email_service import EmailService
from app.modules.accounts.infrastructure.models import AdminModel
from app.modules.catalog.infrastructure.models import ServiceTypeModel
from app.modules.clients.infrastructure.models import ClientModel
from app.modules.notifications.application.use_cases.notify_event import notify_event
from app.modules.service_orders.infrastructure.models import AppointmentModel
from app.modules.staff.domain.entities import Profession, ServiceLevel, ShiftType, Staff
from app.modules.staff.infrastructure.models import (
    StaffAvailabilityModel,
    StaffModel,
    StaffShiftModel,
)
from app.modules.staff.infrastructure.repository import (
    SqlAlchemyShiftRepository,
    SqlAlchemyStaffAvailabilityRepository,
    SqlAlchemyStaffRepository,
)
from app.shared.domain.exceptions import (
    DuplicateEntityError,
    EntityNotFoundError,
    ErrorCode,
    ValidationError,
)
from app.shared.timezone import lima_day_bounds_utc

router = APIRouter(tags=["Personal"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")

CV_CONTENT_TYPES = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
}
MAX_CV_SIZE_BYTES = 10 * 1024 * 1024  # 10MB, igual al límite configurado en el bucket


# ============================================================
# SCHEMAS
# ============================================================


class CreateBankAccountRequest(BaseModel):
    bank_name: str = Field(max_length=100)
    account_number: str = Field(max_length=30)
    cci: str | None = Field(default=None, max_length=30)


class CreateStaffRequest(BaseModel):
    profession: str = Field(description="enfermera | tecnico")
    document_type: str = Field(description="dni | pasaporte")
    document_number: str = Field(max_length=20)
    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    gender: str = Field(description="masculino | femenino")
    birth_date: date
    phone: str = Field(max_length=20)
    email: EmailStr
    address: str | None = None
    address_reference: str | None = None
    work_experience: str | None = None
    education: str | None = None
    cv_url: str | None = None
    levels: list[str] = Field(default_factory=list, description="nivel_1, nivel_2, nivel_3")
    bank_account: CreateBankAccountRequest | None = None


class UploadCvResponse(BaseModel):
    url: str


class SetRateRequest(BaseModel):
    hourly_rate: float = Field(ge=0)
    shift_rate: float = Field(ge=0)
    sunday_surcharge_percent: float = Field(ge=0, le=100)


class SetProcedureRateRequest(BaseModel):
    service_type_id: UUID
    rate: float = Field(ge=0)


class ProcedureRateResponse(BaseModel):
    service_type_id: UUID
    service_type_name: str
    rate: float
    effective_from: str


class UpdateStaffRequest(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    address: str | None = None
    work_experience: str | None = None
    education: str | None = None
    levels: list[str] | None = None
    is_active: bool | None = None


class StaffSummary(BaseModel):
    id: UUID
    profession: str
    first_name: str
    last_name: str
    phone: str
    email: str
    levels: list[str]
    is_active: bool


class BankAccountResponse(BaseModel):
    bank_name: str
    account_last4: str
    cci_last4: str | None = None


class RateResponse(BaseModel):
    hourly_rate: float
    shift_rate: float
    sunday_surcharge_percent: float
    effective_from: str


class StaffDetailResponse(StaffSummary):
    document_type: str
    document_number: str
    gender: str
    birth_date: str
    address: str | None = None
    address_reference: str | None = None
    work_experience: str | None = None
    education: str | None = None
    cv_url: str | None = None
    photo_url: str | None = None
    origin: str
    bank_account: BankAccountResponse | None = None
    current_rate: RateResponse | None = None


class PaginatedStaff(BaseModel):
    items: list[StaffSummary]
    total: int
    page: int
    page_size: int


class ShiftResponse(BaseModel):
    id: UUID
    staff_id: UUID
    client_id: UUID | None = None
    date: str
    shift: str


class CreateShiftRequest(BaseModel):
    client_id: UUID | None = None
    date: date
    shift: ShiftType


class AvailabilityResponse(BaseModel):
    id: UUID
    staff_id: UUID
    date: str
    shift: str


class CreateAvailabilityRequest(BaseModel):
    date: date
    shift: ShiftType


class AggregatedShiftResponse(BaseModel):
    id: UUID
    staff_id: UUID
    staff_name: str
    client_id: UUID | None = None
    client_name: str | None = None
    date: str
    shift: str


class AggregatedAvailabilityResponse(BaseModel):
    id: UUID
    staff_id: UUID
    staff_name: str
    date: str
    shift: str


# ============================================================
# STAFF ENDPOINTS
# ============================================================


@router.get(
    "/staff",
    response_model=PaginatedStaff,
    summary="Listar personal",
    description="Lista paginada con filtros: profesión, búsqueda, activo.",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_staff(
    session: DbSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    profession: str | None = Query(default=None, description="enfermera | tecnico"),
    search: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
) -> PaginatedStaff:
    repo = SqlAlchemyStaffRepository(session)
    staff_list, total = await repo.list_all(
        DEFAULT_ORG,
        profession=profession,
        search=search,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )
    return PaginatedStaff(
        items=[_to_summary(s) for s in staff_list],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/staff",
    response_model=StaffDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear personal",
    dependencies=[Depends(PermissionChecker("personal", "create"))],
)
async def create_staff(
    body: CreateStaffRequest, admin_id: CurrentAdminId, session: DbSession
) -> StaffDetailResponse:
    repo = SqlAlchemyStaffRepository(session)

    existing = await repo.get_by_email(body.email, DEFAULT_ORG)
    if existing:
        raise DuplicateEntityError("Staff", "email", body.email)

    existing_doc = await repo.get_by_document_number(body.document_number, DEFAULT_ORG)
    if existing_doc:
        raise DuplicateEntityError("Staff", "document_number", body.document_number)

    staff = Staff(
        organization_id=DEFAULT_ORG,
        profession=Profession(body.profession),
        document_type=body.document_type,
        document_number=body.document_number,
        first_name=body.first_name,
        last_name=body.last_name,
        gender=body.gender,
        birth_date=body.birth_date,
        phone=body.phone,
        email=body.email,
        address=body.address,
        address_reference=body.address_reference,
        work_experience=body.work_experience,
        education=body.education,
        cv_file_url=body.cv_url,
        levels=[ServiceLevel(lv) for lv in body.levels],
        created_by=admin_id,
    )
    saved = await repo.save(staff, is_new=True)

    if body.bank_account is not None:
        saved = await repo.save_bank_account(
            saved.id,
            bank_name=body.bank_account.bank_name,
            account_number=body.bank_account.account_number,
            cci=body.bank_account.cci,
        )

    return _to_detail(saved)


@router.post(
    "/staff/documents/cv",
    response_model=UploadCvResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Subir CV de personal",
    description=(
        "Sube un archivo (PDF, JPEG o PNG; máx. 10MB) a Supabase Storage y retorna "
        "su URL pública, para usarla luego en `cv_url` al crear/actualizar personal."
    ),
    dependencies=[Depends(PermissionChecker("personal", "create"))],
)
async def upload_staff_cv(file: UploadFile = File(...)) -> UploadCvResponse:
    if file.content_type not in CV_CONTENT_TYPES:
        raise ValidationError(
            f"Tipo de archivo no permitido: '{file.content_type}'. Use PDF, JPEG o PNG."
        )

    content = await file.read()
    if len(content) > MAX_CV_SIZE_BYTES:
        raise ValidationError("El archivo excede el tamaño máximo permitido (10MB).")

    extension = CV_CONTENT_TYPES[file.content_type]
    path = f"cv/{uuid4()}.{extension}"

    storage = SupabaseStorage()
    url = await storage.upload(content, path, file.content_type)
    return UploadCvResponse(url=url)


# ============================================================
# AGGREGATED CALENDAR ENDPOINTS (todo el personal a la vez)
#
# IMPORTANTE: deben registrarse ANTES de las rutas parametrizadas
# "/staff/{staff_id}" — FastAPI intenta la conversión de tipo (UUID) apenas
# encuentra una ruta con la forma correcta y no sigue probando las
# siguientes si falla, así que "/staff/shifts" quedaría enmascarada por
# "/staff/{staff_id}" (con "shifts" como staff_id inválido) si se registrara después.
# ============================================================


@router.get(
    "/staff/shifts",
    response_model=list[AggregatedShiftResponse],
    summary="Calendario agregado de jornadas (todo el personal)",
    description="Evita N llamadas por trabajador: trae jornadas de todos en un rango de fechas.",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_all_shifts(
    session: DbSession,
    date_from: date = Query(...),
    date_to: date = Query(...),
) -> list[AggregatedShiftResponse]:
    stmt = (
        select(StaffShiftModel, StaffModel, ClientModel)
        .join(StaffModel, StaffModel.id == StaffShiftModel.staff_id)
        .outerjoin(ClientModel, ClientModel.id == StaffShiftModel.client_id)
        .where(
            and_(
                StaffShiftModel.date >= date_from,
                StaffShiftModel.date <= date_to,
                StaffModel.deleted_at.is_(None),
            )
        )
        .order_by(StaffShiftModel.date)
    )
    result = await session.execute(stmt)

    responses = []
    for shift, staff, client in result.all():
        client_name = None
        if client is not None:
            client_name = (
                client.business_name
                if client.client_type == "empresa"
                else f"{client.first_name or ''} {client.last_name or ''}".strip()
            )
        responses.append(
            AggregatedShiftResponse(
                id=shift.id,
                staff_id=shift.staff_id,
                staff_name=f"{staff.first_name} {staff.last_name}",
                client_id=shift.client_id,
                client_name=client_name,
                date=shift.date.isoformat(),
                shift=shift.shift,
            )
        )
    return responses


@router.get(
    "/staff/availability",
    response_model=list[AggregatedAvailabilityResponse],
    summary="Calendario agregado de disponibilidad (todo el personal)",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_all_availability(
    session: DbSession,
    date_from: date = Query(...),
    date_to: date = Query(...),
) -> list[AggregatedAvailabilityResponse]:
    stmt = (
        select(StaffAvailabilityModel, StaffModel)
        .join(StaffModel, StaffModel.id == StaffAvailabilityModel.staff_id)
        .where(
            and_(
                StaffAvailabilityModel.date >= date_from,
                StaffAvailabilityModel.date <= date_to,
                StaffModel.deleted_at.is_(None),
            )
        )
        .order_by(StaffAvailabilityModel.date)
    )
    result = await session.execute(stmt)
    return [
        AggregatedAvailabilityResponse(
            id=entry.id,
            staff_id=entry.staff_id,
            staff_name=f"{staff.first_name} {staff.last_name}",
            date=entry.date.isoformat(),
            shift=entry.shift,
        )
        for entry, staff in result.all()
    ]


@router.get(
    "/staff/{staff_id}",
    response_model=StaffDetailResponse,
    summary="Ver personal",
    description="Retorna datos, cuenta bancaria (enmascarada) y tarifa vigente.",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def get_staff(staff_id: UUID, session: DbSession) -> StaffDetailResponse:
    repo = SqlAlchemyStaffRepository(session)
    staff = await repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))
    return _to_detail(staff)


@router.patch(
    "/staff/{staff_id}",
    response_model=StaffDetailResponse,
    summary="Actualizar personal",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def update_staff(
    staff_id: UUID, body: UpdateStaffRequest, session: DbSession
) -> StaffDetailResponse:
    repo = SqlAlchemyStaffRepository(session)
    staff = await repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    if body.first_name is not None:
        staff.first_name = body.first_name
    if body.last_name is not None:
        staff.last_name = body.last_name
    if body.phone is not None:
        staff.phone = body.phone
    if body.email is not None:
        staff.email = body.email
    if body.address is not None:
        staff.address = body.address
    if body.work_experience is not None:
        staff.work_experience = body.work_experience
    if body.education is not None:
        staff.education = body.education
    if body.levels is not None:
        staff.levels = [ServiceLevel(lv) for lv in body.levels]
    if body.is_active is not None:
        staff.is_active = body.is_active

    saved = await repo.save(staff)
    return _to_detail(saved)


class GenerateCredentialsResponse(BaseModel):
    """Resultado de generar/resetear el acceso móvil de un colaborador."""

    message: str
    temporary_password: str


@router.post(
    "/staff/{staff_id}/credentials",
    response_model=GenerateCredentialsResponse,
    summary="Generar/resetear credenciales de acceso móvil",
    description=(
        "Genera una contraseña temporal para `POST /auth/staff/login`, "
        "resetea el bloqueo por intentos fallidos y envía un email de invitación."
    ),
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def generate_staff_credentials(
    staff_id: UUID, session: DbSession
) -> GenerateCredentialsResponse:
    result = await session.execute(
        select(StaffModel).where(and_(StaffModel.id == staff_id, StaffModel.deleted_at.is_(None)))
    )
    staff = result.scalar_one_or_none()
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    temporary_password = secrets.token_urlsafe(9)
    staff.password_hash = bcrypt.hashpw(
        temporary_password.encode("utf-8"), bcrypt.gensalt(12)
    ).decode("utf-8")
    staff.failed_login_attempts = 0
    staff.locked_until = None
    await session.flush()

    email_service = EmailService()
    msg = email_service.build_invite_email(
        f"{staff.first_name} {staff.last_name}", staff.email, temporary_password
    )
    msg.to = staff.email
    await email_service.send(msg)

    return GenerateCredentialsResponse(
        message="Credenciales generadas y enviadas por email",
        temporary_password=temporary_password,
    )


@router.post(
    "/staff/{staff_id}/rate",
    response_model=StaffDetailResponse,
    summary="Configurar tarifa base de jornada (Configuraciones → Jornadas)",
    description=(
        "Define precio por hora, costo por jornada y % de sobretasa dominical. "
        "Versiona la tarifa: cierra la vigente y crea una nueva desde hoy."
    ),
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def set_staff_rate(
    staff_id: UUID, body: SetRateRequest, admin_id: CurrentAdminId, session: DbSession
) -> StaffDetailResponse:
    repo = SqlAlchemyStaffRepository(session)
    staff = await repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    saved = await repo.save_rate(
        staff_id,
        hourly_rate=body.hourly_rate,
        shift_rate=body.shift_rate,
        sunday_surcharge_percent=body.sunday_surcharge_percent,
        created_by=admin_id,
    )
    return _to_detail(saved)


@router.get(
    "/staff/{staff_id}/procedure-rates",
    response_model=list[ProcedureRateResponse],
    summary="Listar tarifas por procedimiento (Configuraciones → Procedimientos)",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_staff_procedure_rates(
    staff_id: UUID, session: DbSession
) -> list[ProcedureRateResponse]:
    repo = SqlAlchemyStaffRepository(session)
    staff = await repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    rates = await repo.list_procedure_rates(staff_id)
    if not rates:
        return []

    service_type_ids = [r.service_type_id for r in rates]
    stmt = select(ServiceTypeModel).where(ServiceTypeModel.id.in_(service_type_ids))
    result = await session.execute(stmt)
    names_by_id = {m.id: m.name for m in result.scalars().all()}

    return [
        ProcedureRateResponse(
            service_type_id=r.service_type_id,
            service_type_name=names_by_id.get(r.service_type_id, "(servicio eliminado)"),
            rate=r.rate,
            effective_from=r.effective_from.isoformat(),
        )
        for r in rates
    ]


@router.post(
    "/staff/{staff_id}/procedure-rates",
    response_model=ProcedureRateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Configurar tarifa por procedimiento (Configuraciones → Procedimientos)",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def set_staff_procedure_rate(
    staff_id: UUID, body: SetProcedureRateRequest, session: DbSession
) -> ProcedureRateResponse:
    repo = SqlAlchemyStaffRepository(session)
    staff = await repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    service_type = await session.get(ServiceTypeModel, body.service_type_id)
    if service_type is None:
        raise EntityNotFoundError("ServiceType", str(body.service_type_id))

    saved = await repo.save_procedure_rate(
        staff_id, service_type_id=body.service_type_id, rate=body.rate
    )
    return ProcedureRateResponse(
        service_type_id=saved.service_type_id,
        service_type_name=service_type.name,
        rate=saved.rate,
        effective_from=saved.effective_from.isoformat(),
    )


@router.delete(
    "/staff/{staff_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar personal (soft delete)",
    dependencies=[Depends(PermissionChecker("personal", "delete"))],
)
async def delete_staff(staff_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyStaffRepository(session)
    staff = await repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))
    await repo.delete(staff_id)


# ============================================================
# SHIFT ENDPOINTS
# ============================================================


@router.get(
    "/staff/{staff_id}/shifts",
    response_model=list[ShiftResponse],
    summary="Listar jornadas/disponibilidad",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_shifts(
    staff_id: UUID,
    session: DbSession,
    date_from: date | None = Query(default=None, description="YYYY-MM-DD"),
    date_to: date | None = Query(default=None, description="YYYY-MM-DD"),
) -> list[ShiftResponse]:
    repo = SqlAlchemyShiftRepository(session)
    shifts = await repo.list_by_staff(staff_id, date_from=date_from, date_to=date_to)
    return [
        ShiftResponse(
            id=s.id,
            staff_id=s.staff_id,
            client_id=s.client_id,
            date=s.date.isoformat(),
            shift=s.shift.value,
        )
        for s in shifts
    ]


@router.post(
    "/staff/{staff_id}/shifts",
    response_model=ShiftResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear jornada",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def create_shift(
    staff_id: UUID, body: CreateShiftRequest, session: DbSession
) -> ShiftResponse:
    from app.modules.staff.domain.entities import StaffShift

    shift = StaffShift(
        staff_id=staff_id,
        client_id=body.client_id,
        date=body.date,
        shift=body.shift,
    )
    repo = SqlAlchemyShiftRepository(session)
    saved = await repo.save(shift)
    return ShiftResponse(
        id=saved.id,
        staff_id=saved.staff_id,
        client_id=saved.client_id,
        date=saved.date.isoformat(),
        shift=saved.shift.value,
    )


@router.delete(
    "/staff/{staff_id}/shifts/{shift_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar jornada",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def delete_shift(staff_id: UUID, shift_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyShiftRepository(session)
    await repo.delete(shift_id)


# ============================================================
# AVAILABILITY ENDPOINTS (disponibilidad propia, sin cliente)
# ============================================================


@router.get(
    "/staff/{staff_id}/availability",
    response_model=list[AvailabilityResponse],
    summary="Listar disponibilidad declarada por el colaborador",
    dependencies=[Depends(PermissionChecker("personal", "view"))],
)
async def list_availability(
    staff_id: UUID,
    session: DbSession,
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
) -> list[AvailabilityResponse]:
    repo = SqlAlchemyStaffAvailabilityRepository(session)
    entries = await repo.list_by_staff(staff_id, year, month)
    return [
        AvailabilityResponse(
            id=e.id, staff_id=e.staff_id, date=e.date.isoformat(), shift=e.shift.value
        )
        for e in entries
    ]


# Estados de cita que representan un compromiso real pendiente ese día — si
# el colaborador se marca "no_disponible" con una de estas, hay una
# contradicción real (dice que no puede atender, pero tiene una visita
# asignada o en curso). `completado`/`cancelado`/`pendiente` (sin staff_id
# confirmado) no cuentan: ya pasaron o nunca se concretaron.
_APPOINTMENT_STATUSES_BLOCKING_UNAVAILABLE = {"asignado", "en_progreso"}


async def _assert_no_unavailable_conflict(
    session: DbSession, staff_id: UUID, declared_date: date, shift: ShiftType
) -> None:
    """`no_disponible` bloquea el día completo — si ya hay una cita
    asignada/en curso ese día para este colaborador, marcarse no disponible
    es una contradicción real (la cita sigue pendiente de atender, sin
    importar lo que diga Disponibilidad). No aplica a otros turnos
    (mañana/tarde/etc.): declarar disponibilidad en un turno específico no
    contradice tener una cita asignada en un turno distinto ese mismo día."""
    if shift != ShiftType.NO_DISPONIBLE:
        return

    day_start_utc, day_end_utc = lima_day_bounds_utc(declared_date)
    stmt = select(AppointmentModel.id).where(
        and_(
            AppointmentModel.staff_id == staff_id,
            AppointmentModel.scheduled_at >= day_start_utc,
            AppointmentModel.scheduled_at <= day_end_utc,
            AppointmentModel.status.in_(_APPOINTMENT_STATUSES_BLOCKING_UNAVAILABLE),
        )
    )
    conflict = (await session.execute(stmt)).scalar_one_or_none()
    if conflict is not None:
        raise ValidationError(
            "No puedes marcarte no disponible: ya tienes una cita asignada "
            f"este día ({declared_date.isoformat()})."
        )


async def _active_admin_ids(session: DbSession) -> list[UUID]:
    """IDs de admins activos — destinatarios de las notificaciones de sistema
    que le interesan al backoffice (campanita). Mismo criterio que
    `service_orders/api/router.py::_active_admin_ids` (duplicado a propósito,
    evita un import cruzado de un helper "privado" entre módulos)."""
    result = await session.execute(
        select(AdminModel.id).where(AdminModel.is_active.is_(True), AdminModel.deleted_at.is_(None))
    )
    return list(result.scalars().all())


async def _notify_unavailable(
    session: DbSession, staff_id: UUID, staff_name: str, declared_date: date, shift: ShiftType
) -> None:
    """`personal_no_disponible` — solo cuando `shift == no_disponible`;
    avisa a los admins para que puedan reasignar si hacía falta."""
    if shift != ShiftType.NO_DISPONIBLE:
        return
    await notify_event(
        session,
        event_type="personal_no_disponible",
        title="Personal no disponible",
        message=f"{staff_name} se declaró no disponible el {declared_date.isoformat()}.",
        admin_ids=await _active_admin_ids(session),
    )


@router.post(
    "/staff/{staff_id}/availability",
    response_model=AvailabilityResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Declarar disponibilidad para una fecha",
    description=(
        "Una sola entrada por fecha por colaborador: si ya existe una "
        "declaración para esa fecha, la reemplaza en vez de duplicarla. "
        "'no_disponible' da 422 si el colaborador ya tiene una cita "
        "asignada o en curso ese día."
    ),
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def create_availability(
    staff_id: UUID, body: CreateAvailabilityRequest, session: DbSession
) -> AvailabilityResponse:
    from app.modules.staff.domain.entities import StaffAvailability

    staff_repo = SqlAlchemyStaffRepository(session)
    staff = await staff_repo.get_by_id(staff_id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(staff_id))

    await _assert_no_unavailable_conflict(session, staff_id, body.date, body.shift)

    repo = SqlAlchemyStaffAvailabilityRepository(session)
    saved = await repo.upsert(
        StaffAvailability(staff_id=staff_id, date=body.date, shift=body.shift)
    )
    await _notify_unavailable(
        session, staff_id, f"{staff.first_name} {staff.last_name}", body.date, body.shift
    )
    return AvailabilityResponse(
        id=saved.id, staff_id=saved.staff_id, date=saved.date.isoformat(), shift=saved.shift.value
    )


@router.delete(
    "/staff/{staff_id}/availability/{availability_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar una entrada de disponibilidad",
    dependencies=[Depends(PermissionChecker("personal", "edit"))],
)
async def delete_availability(
    staff_id: UUID, availability_id: UUID, session: DbSession
) -> None:
    repo = SqlAlchemyStaffAvailabilityRepository(session)
    await repo.delete(availability_id)


# ============================================================
# ME (personal autenticado — app móvil)
# ============================================================


def _require_staff(principal: CurrentPrincipal) -> None:
    if principal.role != "staff":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ErrorCode.FORBIDDEN, "message": "Solo disponible para personal"},
        )


@router.get(
    "/me/shifts",
    response_model=list[ShiftResponse],
    summary="Mis jornadas asignadas (personal)",
)
async def list_my_shifts(
    principal: CurrentPrincipal,
    session: DbSession,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> list[ShiftResponse]:
    _require_staff(principal)
    repo = SqlAlchemyShiftRepository(session)
    shifts = await repo.list_by_staff(principal.id, date_from=date_from, date_to=date_to)
    return [
        ShiftResponse(
            id=s.id, staff_id=s.staff_id, client_id=s.client_id, date=s.date.isoformat(),
            shift=s.shift.value,
        )
        for s in shifts
    ]


@router.get(
    "/me/availability",
    response_model=list[AvailabilityResponse],
    summary="Mi disponibilidad declarada (personal)",
)
async def list_my_availability(
    principal: CurrentPrincipal,
    session: DbSession,
    year: int = Query(ge=2000, le=2100),
    month: int = Query(ge=1, le=12),
) -> list[AvailabilityResponse]:
    _require_staff(principal)
    repo = SqlAlchemyStaffAvailabilityRepository(session)
    entries = await repo.list_by_staff(principal.id, year, month)
    return [
        AvailabilityResponse(
            id=e.id, staff_id=e.staff_id, date=e.date.isoformat(), shift=e.shift.value
        )
        for e in entries
    ]


@router.post(
    "/me/availability",
    response_model=AvailabilityResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Declarar mi disponibilidad (personal)",
    description=(
        "Una sola entrada por fecha: si ya existe, la reemplaza en vez de duplicarla. "
        "'no_disponible' da 422 si ya tienes una cita asignada o en curso ese día."
    ),
)
async def create_my_availability(
    body: CreateAvailabilityRequest, principal: CurrentPrincipal, session: DbSession
) -> AvailabilityResponse:
    _require_staff(principal)
    from app.modules.staff.domain.entities import StaffAvailability

    await _assert_no_unavailable_conflict(session, principal.id, body.date, body.shift)

    repo = SqlAlchemyStaffAvailabilityRepository(session)
    saved = await repo.upsert(
        StaffAvailability(staff_id=principal.id, date=body.date, shift=body.shift)
    )
    staff = await SqlAlchemyStaffRepository(session).get_by_id(principal.id)
    staff_name = f"{staff.first_name} {staff.last_name}" if staff else "Un colaborador"
    await _notify_unavailable(session, principal.id, staff_name, body.date, body.shift)
    return AvailabilityResponse(
        id=saved.id, staff_id=saved.staff_id, date=saved.date.isoformat(), shift=saved.shift.value
    )


@router.delete(
    "/me/availability/{availability_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar mi disponibilidad (personal)",
)
async def delete_my_availability(
    availability_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> None:
    _require_staff(principal)
    result = await session.execute(
        select(StaffAvailabilityModel).where(StaffAvailabilityModel.id == availability_id)
    )
    model = result.scalar_one_or_none()
    if model is None or model.staff_id != principal.id:
        raise EntityNotFoundError("StaffAvailability", str(availability_id))
    repo = SqlAlchemyStaffAvailabilityRepository(session)
    await repo.delete(availability_id)


# ============================================================
# HELPERS
# ============================================================


def _to_summary(staff: Staff) -> StaffSummary:
    return StaffSummary(
        id=staff.id,
        profession=staff.profession.value,
        first_name=staff.first_name,
        last_name=staff.last_name,
        phone=staff.phone,
        email=staff.email,
        levels=[lv.value for lv in staff.levels],
        is_active=staff.is_active,
    )


def _to_detail(staff: Staff) -> StaffDetailResponse:
    bank = None
    if staff.bank_account:
        bank = BankAccountResponse(
            bank_name=staff.bank_account.bank_name,
            account_last4=staff.bank_account.account_number_last4,
            cci_last4=staff.bank_account.cci_last4,
        )

    rate = None
    if staff.current_rate:
        rate = RateResponse(
            hourly_rate=staff.current_rate.hourly_rate,
            shift_rate=staff.current_rate.shift_rate,
            sunday_surcharge_percent=staff.current_rate.sunday_surcharge_percent,
            effective_from=staff.current_rate.effective_from.isoformat(),
        )

    return StaffDetailResponse(
        id=staff.id,
        profession=staff.profession.value,
        first_name=staff.first_name,
        last_name=staff.last_name,
        phone=staff.phone,
        email=staff.email,
        levels=[lv.value for lv in staff.levels],
        is_active=staff.is_active,
        document_type=staff.document_type,
        document_number=staff.document_number,
        gender=staff.gender,
        birth_date=staff.birth_date.isoformat() if staff.birth_date else "",
        address=staff.address,
        address_reference=staff.address_reference,
        work_experience=staff.work_experience,
        education=staff.education,
        cv_url=staff.cv_file_url,
        photo_url=staff.photo_url,
        origin=staff.origin,
        bank_account=bank,
        current_rate=rate,
    )
