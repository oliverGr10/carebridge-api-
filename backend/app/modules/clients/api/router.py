"""
Clients Module — API Router.

Endpoints:
  CLIENTES:
  GET    /api/v1/clients              → Listar clientes (filtros, paginación)
  POST   /api/v1/clients              → Crear cliente
  GET    /api/v1/clients/{id}         → Ver cliente con sus pacientes
  PATCH  /api/v1/clients/{id}         → Actualizar cliente
  DELETE /api/v1/clients/{id}         → Soft delete

  PACIENTES:
  GET    /api/v1/clients/{id}/patients     → Listar pacientes de un cliente
  POST   /api/v1/clients/{id}/patients     → Crear paciente para un cliente
  GET    /api/v1/patients/{id}             → Ver paciente
  PATCH  /api/v1/patients/{id}             → Actualizar paciente
  DELETE /api/v1/patients/{id}             → Soft delete paciente
"""

import secrets
from datetime import date, datetime
from uuid import UUID

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import and_, select

from app.api.dependencies import CurrentAdminId, CurrentPrincipal, DbSession, PermissionChecker
from app.modules.accounts.infrastructure.email_service import EmailService
from app.modules.clients.domain.entities import Client, ClientType, DocumentType, Gender, Patient
from app.modules.clients.infrastructure.models import ClientModel
from app.modules.clients.infrastructure.repository import (
    SqlAlchemyClientRepository,
    SqlAlchemyPatientRepository,
)
from app.shared.domain.exceptions import EntityNotFoundError, ErrorCode, ValidationError

router = APIRouter(tags=["Clientes & Pacientes"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")

# ============================================================
# SCHEMAS
# ============================================================


class LocationSchema(BaseModel):
    address: str
    address_reference: str | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class PersonaNaturalFields(BaseModel):
    document_type: str = Field(description="dni | pasaporte")
    document_number: str = Field(max_length=20)
    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    gender: str = Field(description="masculino | femenino")
    birth_date: date


class EmpresaFields(BaseModel):
    ruc: str = Field(max_length=11, min_length=11)
    business_name: str = Field(max_length=255)
    legal_rep_first_name: str = Field(max_length=100)
    legal_rep_last_name: str = Field(max_length=100)
    manager_first_name: str = Field(max_length=100)
    manager_last_name: str = Field(max_length=100)


class CreateClientRequest(BaseModel):
    """Crear cliente. Según client_type, enviar persona_natural o empresa."""

    client_type: str = Field(description="empresa | persona_natural")
    email: EmailStr
    phone: str = Field(max_length=20)
    landline: str | None = None
    location: LocationSchema
    consent_given: bool = False
    # Campos específicos por tipo
    persona_natural: PersonaNaturalFields | None = None
    empresa: EmpresaFields | None = None


class UpdateClientRequest(BaseModel):
    """Campos actualizables (todos opcionales). client_type NO se puede cambiar."""

    email: EmailStr | None = None
    phone: str | None = None
    landline: str | None = None
    location: LocationSchema | None = None
    is_active: bool | None = None
    # Persona Natural
    first_name: str | None = None
    last_name: str | None = None
    document_number: str | None = None
    gender: str | None = None
    birth_date: date | None = None
    # Empresa
    business_name: str | None = None
    legal_rep_first_name: str | None = None
    legal_rep_last_name: str | None = None
    manager_first_name: str | None = None
    manager_last_name: str | None = None


class ClientResponse(BaseModel):
    id: UUID
    client_type: str
    email: str
    phone: str
    display_name: str
    is_active: bool
    origin: str
    created_at: str


class ClientDetailResponse(ClientResponse):
    landline: str | None = None
    address: str
    address_reference: str | None = None
    latitude: float
    longitude: float
    consent_given: bool
    # Persona Natural
    document_type: str | None = None
    document_number: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    gender: str | None = None
    birth_date: str | None = None
    # Empresa
    ruc: str | None = None
    business_name: str | None = None
    legal_rep_first_name: str | None = None
    legal_rep_last_name: str | None = None
    manager_first_name: str | None = None
    manager_last_name: str | None = None
    photo_url: str | None = None
    # Pacientes
    patients: list["PatientResponse"] = []


class PaginatedClients(BaseModel):
    items: list[ClientResponse]
    total: int
    page: int
    page_size: int


class CreatePatientRequest(BaseModel):
    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    document_type: str = Field(description="dni | pasaporte")
    document_number: str = Field(max_length=20)
    phone: str | None = None
    email: EmailStr | None = None
    gender: str | None = None
    birth_date: date | None = None
    address: str | None = None
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    notes: str | None = None

    @field_validator("birth_date")
    @classmethod
    def birth_date_not_future(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("birth_date no puede ser una fecha futura")
        return value


class UpdatePatientRequest(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    document_type: str | None = None
    document_number: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    gender: str | None = None
    birth_date: date | None = None
    address: str | None = None
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    notes: str | None = None
    is_active: bool | None = None

    @field_validator("birth_date")
    @classmethod
    def birth_date_not_future(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("birth_date no puede ser una fecha futura")
        return value


class PatientResponse(BaseModel):
    id: UUID
    client_id: UUID
    first_name: str
    last_name: str
    document_type: str | None = None
    document_number: str | None = None
    phone: str | None = None
    email: str | None = None
    gender: str | None = None
    birth_date: date | None = None
    address: str | None = None
    address_reference: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    notes: str | None = None
    is_active: bool


# ============================================================
# CLIENT ENDPOINTS
# ============================================================


@router.get(
    "/clients",
    response_model=PaginatedClients,
    summary="Listar clientes",
    description="Lista paginada con filtros: tipo, búsqueda, origen.",
    dependencies=[Depends(PermissionChecker("clientes", "view"))],
)
async def list_clients(
    session: DbSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    client_type: str | None = Query(default=None, description="empresa | persona_natural"),
    search: str | None = Query(default=None, description="Busca en nombre, email, documento"),
    origin: str | None = Query(default=None, description="app | web | backoffice"),
) -> PaginatedClients:
    repo = SqlAlchemyClientRepository(session)
    clients, total = await repo.list_all(
        DEFAULT_ORG,
        client_type=client_type,
        search=search,
        origin=origin,
        page=page,
        page_size=page_size,
    )
    return PaginatedClients(
        items=[_client_to_summary(c) for c in clients],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/clients",
    response_model=ClientDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear cliente",
    description=(
        "Crea un cliente (Empresa o Persona Natural).\n\n"
        "- Tipo `persona_natural`: requiere campo `persona_natural`\n"
        "- Tipo `empresa`: requiere campo `empresa`"
    ),
    dependencies=[Depends(PermissionChecker("clientes", "create"))],
)
async def create_client(
    body: CreateClientRequest, admin_id: CurrentAdminId, session: DbSession
) -> ClientDetailResponse:
    repo = SqlAlchemyClientRepository(session)

    if body.client_type == "persona_natural" and body.persona_natural is None:
        raise ValidationError("Campos de persona_natural son requeridos")
    if body.client_type == "empresa" and body.empresa is None:
        raise ValidationError("Campos de empresa son requeridos")

    existing = await repo.get_by_email(body.email, DEFAULT_ORG)
    if existing:
        from app.shared.domain.exceptions import DuplicateEntityError

        raise DuplicateEntityError("Client", "email", body.email)

    client = Client(
        organization_id=DEFAULT_ORG,
        client_type=ClientType(body.client_type),
        email=body.email,
        phone=body.phone,
        landline=body.landline,
        address=body.location.address,
        address_reference=body.location.address_reference,
        latitude=body.location.latitude,
        longitude=body.location.longitude,
        origin="backoffice",
        consent_given=body.consent_given,
        consent_given_at=datetime.utcnow() if body.consent_given else None,
        created_by=admin_id,
    )

    if body.persona_natural:
        pn = body.persona_natural
        client.document_type = DocumentType(pn.document_type)
        client.document_number = pn.document_number
        client.first_name = pn.first_name
        client.last_name = pn.last_name
        client.gender = Gender(pn.gender)
        client.birth_date = pn.birth_date

    if body.empresa:
        emp = body.empresa
        client.ruc = emp.ruc
        client.business_name = emp.business_name
        client.legal_rep_first_name = emp.legal_rep_first_name
        client.legal_rep_last_name = emp.legal_rep_last_name
        client.manager_first_name = emp.manager_first_name
        client.manager_last_name = emp.manager_last_name

    saved = await repo.save(client, is_new=True)
    return _client_to_detail(saved)


@router.get(
    "/clients/{client_id}",
    response_model=ClientDetailResponse,
    summary="Ver cliente",
    description="Retorna datos completos del cliente y sus pacientes.",
    dependencies=[Depends(PermissionChecker("clientes", "view"))],
)
async def get_client(client_id: UUID, session: DbSession) -> ClientDetailResponse:
    repo = SqlAlchemyClientRepository(session)
    client = await repo.get_by_id(client_id)
    if client is None:
        raise EntityNotFoundError("Client", str(client_id))

    patient_repo = SqlAlchemyPatientRepository(session)
    patients = await patient_repo.list_by_client(client_id)
    client.patients = patients

    return _client_to_detail(client)


@router.patch(
    "/clients/{client_id}",
    response_model=ClientDetailResponse,
    summary="Actualizar cliente",
    description="Actualiza campos del cliente. `client_type` NO se puede cambiar.",
    dependencies=[Depends(PermissionChecker("clientes", "edit"))],
)
async def update_client(
    client_id: UUID, body: UpdateClientRequest, session: DbSession
) -> ClientDetailResponse:
    repo = SqlAlchemyClientRepository(session)
    client = await repo.get_by_id(client_id)
    if client is None:
        raise EntityNotFoundError("Client", str(client_id))

    if body.email is not None:
        client.email = body.email
    if body.phone is not None:
        client.phone = body.phone
    if body.landline is not None:
        client.landline = body.landline
    if body.is_active is not None:
        client.is_active = body.is_active
    if body.location:
        client.address = body.location.address
        client.address_reference = body.location.address_reference
        client.latitude = body.location.latitude
        client.longitude = body.location.longitude
    # Persona Natural
    if body.first_name is not None:
        client.first_name = body.first_name
    if body.last_name is not None:
        client.last_name = body.last_name
    if body.document_number is not None:
        client.document_number = body.document_number
    if body.gender is not None:
        client.gender = Gender(body.gender)
    if body.birth_date is not None:
        client.birth_date = body.birth_date
    # Empresa
    if body.business_name is not None:
        client.business_name = body.business_name
    if body.legal_rep_first_name is not None:
        client.legal_rep_first_name = body.legal_rep_first_name
    if body.legal_rep_last_name is not None:
        client.legal_rep_last_name = body.legal_rep_last_name
    if body.manager_first_name is not None:
        client.manager_first_name = body.manager_first_name
    if body.manager_last_name is not None:
        client.manager_last_name = body.manager_last_name

    saved = await repo.save(client)
    return _client_to_detail(saved)


class GenerateCredentialsResponse(BaseModel):
    """Resultado de generar/resetear el acceso móvil de un cliente."""

    message: str
    temporary_password: str


@router.post(
    "/clients/{client_id}/credentials",
    response_model=GenerateCredentialsResponse,
    summary="Generar/resetear credenciales de acceso móvil",
    description=(
        "Genera una contraseña temporal para `POST /auth/client/login`, "
        "resetea el bloqueo por intentos fallidos y envía un email de invitación."
    ),
    dependencies=[Depends(PermissionChecker("clientes", "edit"))],
)
async def generate_client_credentials(
    client_id: UUID, session: DbSession
) -> GenerateCredentialsResponse:
    result = await session.execute(
        select(ClientModel).where(
            and_(ClientModel.id == client_id, ClientModel.deleted_at.is_(None))
        )
    )
    client = result.scalar_one_or_none()
    if client is None:
        raise EntityNotFoundError("Client", str(client_id))

    temporary_password = secrets.token_urlsafe(9)
    client.password_hash = bcrypt.hashpw(
        temporary_password.encode("utf-8"), bcrypt.gensalt(12)
    ).decode("utf-8")
    client.failed_login_attempts = 0
    client.locked_until = None
    await session.flush()

    name = (
        f"{client.first_name or ''} {client.last_name or ''}".strip()
        or client.business_name
        or ""
    )
    email_service = EmailService()
    msg = email_service.build_invite_email(name, client.email, temporary_password)
    msg.to = client.email
    await email_service.send(msg)

    return GenerateCredentialsResponse(
        message="Credenciales generadas y enviadas por email",
        temporary_password=temporary_password,
    )


@router.delete(
    "/clients/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar cliente",
    description="Soft delete. El cliente y sus pacientes dejan de aparecer.",
    dependencies=[Depends(PermissionChecker("clientes", "delete"))],
)
async def delete_client(client_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyClientRepository(session)
    client = await repo.get_by_id(client_id)
    if client is None:
        raise EntityNotFoundError("Client", str(client_id))
    await repo.delete(client_id)


# ============================================================
# PATIENT ENDPOINTS
# ============================================================


@router.get(
    "/clients/{client_id}/patients",
    response_model=list[PatientResponse],
    summary="Listar pacientes de un cliente",
    dependencies=[Depends(PermissionChecker("clientes", "view"))],
)
async def list_patients(client_id: UUID, session: DbSession) -> list[PatientResponse]:
    repo = SqlAlchemyPatientRepository(session)
    patients = await repo.list_by_client(client_id)
    return [_patient_to_response(p) for p in patients]


@router.post(
    "/clients/{client_id}/patients",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear paciente",
    description="Crea un paciente asociado a un cliente.",
    dependencies=[Depends(PermissionChecker("clientes", "create"))],
)
async def create_patient(
    client_id: UUID, body: CreatePatientRequest, session: DbSession
) -> PatientResponse:
    client_repo = SqlAlchemyClientRepository(session)
    client = await client_repo.get_by_id(client_id)
    if client is None:
        raise EntityNotFoundError("Client", str(client_id))

    patient = Patient(
        client_id=client_id,
        organization_id=DEFAULT_ORG,
        first_name=body.first_name,
        last_name=body.last_name,
        document_type=DocumentType(body.document_type) if body.document_type else None,
        document_number=body.document_number,
        phone=body.phone,
        email=body.email,
        gender=Gender(body.gender) if body.gender else None,
        birth_date=body.birth_date,
        address=body.address,
        address_reference=body.address_reference,
        latitude=body.latitude,
        longitude=body.longitude,
        notes=body.notes,
    )
    repo = SqlAlchemyPatientRepository(session)
    saved = await repo.save(patient)
    return _patient_to_response(saved)


@router.get(
    "/patients/{patient_id}",
    response_model=PatientResponse,
    summary="Ver paciente",
    dependencies=[Depends(PermissionChecker("clientes", "view"))],
)
async def get_patient(patient_id: UUID, session: DbSession) -> PatientResponse:
    repo = SqlAlchemyPatientRepository(session)
    patient = await repo.get_by_id(patient_id)
    if patient is None:
        raise EntityNotFoundError("Patient", str(patient_id))
    return _patient_to_response(patient)


@router.patch(
    "/patients/{patient_id}",
    response_model=PatientResponse,
    summary="Actualizar paciente",
    dependencies=[Depends(PermissionChecker("clientes", "edit"))],
)
async def update_patient(
    patient_id: UUID, body: UpdatePatientRequest, session: DbSession
) -> PatientResponse:
    repo = SqlAlchemyPatientRepository(session)
    patient = await repo.get_by_id(patient_id)
    if patient is None:
        raise EntityNotFoundError("Patient", str(patient_id))

    _apply_patient_update(patient, body)
    saved = await repo.save(patient)
    return _patient_to_response(saved)


@router.delete(
    "/patients/{patient_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar paciente",
    dependencies=[Depends(PermissionChecker("clientes", "delete"))],
)
async def delete_patient(patient_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyPatientRepository(session)
    patient = await repo.get_by_id(patient_id)
    if patient is None:
        raise EntityNotFoundError("Patient", str(patient_id))
    await repo.delete(patient_id)


# ============================================================
# ME ENDPOINTS (cliente autenticado — app móvil)
# ============================================================

# `/me/profile` (GET/PATCH) es genérico para cliente/personal y vive en
# `mobile_auth/api/router.py` (branch por `principal.role`) — no aquí, para
# no registrar dos handlers distintos en el mismo path (colisión silenciosa:
# FastAPI usaría siempre el primero registrado e ignoraría el segundo).


def _require_client(principal: CurrentPrincipal) -> None:
    if principal.role != "client":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ErrorCode.FORBIDDEN, "message": "Solo disponible para clientes"},
        )


@router.get(
    "/me/patients",
    response_model=list[PatientResponse],
    summary="Listar mis pacientes (cliente)",
)
async def list_my_patients(
    principal: CurrentPrincipal, session: DbSession
) -> list[PatientResponse]:
    _require_client(principal)
    repo = SqlAlchemyPatientRepository(session)
    patients = await repo.list_by_client(principal.id)
    return [_patient_to_response(p) for p in patients]


@router.post(
    "/me/patients",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear paciente propio (cliente)",
)
async def create_my_patient(
    body: CreatePatientRequest, principal: CurrentPrincipal, session: DbSession
) -> PatientResponse:
    _require_client(principal)
    patient = Patient(
        client_id=principal.id,
        organization_id=DEFAULT_ORG,
        first_name=body.first_name,
        last_name=body.last_name,
        document_type=DocumentType(body.document_type) if body.document_type else None,
        document_number=body.document_number,
        phone=body.phone,
        email=body.email,
        gender=Gender(body.gender) if body.gender else None,
        birth_date=body.birth_date,
        address=body.address,
        address_reference=body.address_reference,
        latitude=body.latitude,
        longitude=body.longitude,
        notes=body.notes,
    )
    repo = SqlAlchemyPatientRepository(session)
    saved = await repo.save(patient)
    return _patient_to_response(saved)


@router.get(
    "/me/patients/{patient_id}",
    response_model=PatientResponse,
    summary="Ver mi paciente (cliente)",
)
async def get_my_patient(
    patient_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> PatientResponse:
    _require_client(principal)
    repo = SqlAlchemyPatientRepository(session)
    patient = await repo.get_by_id(patient_id)
    if patient is None or patient.client_id != principal.id:
        raise EntityNotFoundError("Patient", str(patient_id))
    return _patient_to_response(patient)


@router.patch(
    "/me/patients/{patient_id}",
    response_model=PatientResponse,
    summary="Actualizar mi paciente (cliente)",
)
async def update_my_patient(
    patient_id: UUID, body: UpdatePatientRequest, principal: CurrentPrincipal, session: DbSession
) -> PatientResponse:
    _require_client(principal)
    repo = SqlAlchemyPatientRepository(session)
    patient = await repo.get_by_id(patient_id)
    if patient is None or patient.client_id != principal.id:
        raise EntityNotFoundError("Patient", str(patient_id))

    _apply_patient_update(patient, body)
    saved = await repo.save(patient)
    return _patient_to_response(saved)


@router.delete(
    "/me/patients/{patient_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar mi paciente (cliente)",
)
async def delete_my_patient(
    patient_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> None:
    _require_client(principal)
    repo = SqlAlchemyPatientRepository(session)
    patient = await repo.get_by_id(patient_id)
    if patient is None or patient.client_id != principal.id:
        raise EntityNotFoundError("Patient", str(patient_id))
    await repo.delete(patient_id)


# ============================================================
# HELPERS
# ============================================================


def _apply_patient_update(patient: Patient, body: UpdatePatientRequest) -> None:
    if body.first_name is not None:
        patient.first_name = body.first_name
    if body.last_name is not None:
        patient.last_name = body.last_name
    if body.document_type is not None:
        patient.document_type = DocumentType(body.document_type)
    if body.document_number is not None:
        patient.document_number = body.document_number
    if body.phone is not None:
        patient.phone = body.phone
    if body.email is not None:
        patient.email = body.email
    if body.gender is not None:
        patient.gender = Gender(body.gender)
    if body.birth_date is not None:
        patient.birth_date = body.birth_date
    if body.address is not None:
        patient.address = body.address
    if body.address_reference is not None:
        patient.address_reference = body.address_reference
    if body.latitude is not None:
        patient.latitude = body.latitude
    if body.longitude is not None:
        patient.longitude = body.longitude
    if body.notes is not None:
        patient.notes = body.notes
    if body.is_active is not None:
        patient.is_active = body.is_active


def _client_to_summary(client: Client) -> ClientResponse:
    return ClientResponse(
        id=client.id,
        client_type=client.client_type.value,
        email=client.email,
        phone=client.phone,
        display_name=client.display_name,
        is_active=client.is_active,
        origin=client.origin,
        created_at=client.created_at.isoformat(),
    )


def _client_to_detail(client: Client) -> ClientDetailResponse:
    return ClientDetailResponse(
        id=client.id,
        client_type=client.client_type.value,
        email=client.email,
        phone=client.phone,
        display_name=client.display_name,
        is_active=client.is_active,
        origin=client.origin,
        created_at=client.created_at.isoformat(),
        landline=client.landline,
        address=client.address,
        address_reference=client.address_reference,
        latitude=client.latitude,
        longitude=client.longitude,
        consent_given=client.consent_given,
        document_type=client.document_type.value if client.document_type else None,
        document_number=client.document_number,
        first_name=client.first_name,
        last_name=client.last_name,
        gender=client.gender.value if client.gender else None,
        birth_date=client.birth_date.isoformat() if client.birth_date else None,
        ruc=client.ruc,
        business_name=client.business_name,
        legal_rep_first_name=client.legal_rep_first_name,
        legal_rep_last_name=client.legal_rep_last_name,
        manager_first_name=client.manager_first_name,
        manager_last_name=client.manager_last_name,
        photo_url=client.photo_url,
        patients=[_patient_to_response(p) for p in client.patients],
    )


def _patient_to_response(patient: Patient) -> PatientResponse:
    return PatientResponse(
        id=patient.id,
        client_id=patient.client_id,
        first_name=patient.first_name,
        last_name=patient.last_name,
        document_type=patient.document_type.value if patient.document_type else None,
        document_number=patient.document_number,
        phone=patient.phone,
        email=patient.email,
        gender=patient.gender.value if patient.gender else None,
        birth_date=patient.birth_date,
        address=patient.address,
        address_reference=patient.address_reference,
        latitude=patient.latitude,
        longitude=patient.longitude,
        notes=patient.notes,
        is_active=patient.is_active,
    )
