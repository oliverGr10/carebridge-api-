"""
Mobile Auth Module — API Router.

Autenticación de clientes y personal para la app móvil. Comparte convenciones
con `accounts/api/router.py` (Admin) pero es un flujo separado: usa las
tablas `refresh_tokens`/`device_tokens` (nuevas, stateful) en vez del refresh
stateless de Admin, y opera directamente sobre StaffModel/ClientModel (no
sobre las entidades de dominio ricas de esos módulos) — mismo atajo que ya
usa `accounts/application/use_cases/password.py` para Admin.

Endpoints:
  POST   /api/v1/auth/client/register           → Registro de cliente (app)
  POST   /api/v1/auth/client/login               → Login de cliente
  POST   /api/v1/auth/staff/login                → Login de personal
  POST   /api/v1/auth/client/forgot-password     → Solicitar reset (cliente)
  POST   /api/v1/auth/staff/forgot-password      → Solicitar reset (personal)
  GET    /api/v1/me/profile                      → Ver mi perfil (cliente o personal)
  PATCH  /api/v1/me/profile                      → Actualizar mi perfil (cliente o personal)
  POST   /api/v1/me/profile/photo                → Subir mi foto de perfil
  DELETE /api/v1/me/profile/photo                → Quitar mi foto de perfil
  POST   /api/v1/me/devices                      → Registrar device token (push)
  DELETE /api/v1/me/devices/{token}              → Eliminar device token
"""

import hashlib
import secrets
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

import bcrypt
from fastapi import APIRouter, File, HTTPException, UploadFile, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, select, update

from app.api.dependencies import AppSettings, CurrentPrincipal, DbSession
from app.config import get_settings
from app.infrastructure.storage.supabase_storage import SupabaseStorage
from app.modules.accounts.infrastructure.email_service import EmailService
from app.modules.accounts.infrastructure.models_reset import PasswordResetTokenModel
from app.modules.clients.api.router import ClientDetailResponse, _client_to_detail
from app.modules.clients.infrastructure.models import ClientModel
from app.modules.clients.infrastructure.repository import (
    SqlAlchemyClientRepository,
    SqlAlchemyPatientRepository,
)
from app.modules.mobile_auth.infrastructure.models import DeviceTokenModel, RefreshTokenModel
from app.modules.mobile_auth.security import (
    is_locked,
    record_failed_attempt,
    record_successful_login,
)
from app.modules.mobile_auth.tokens import create_access_token, create_refresh_token, hash_token
from app.modules.staff.api.router import StaffDetailResponse, _to_detail
from app.modules.staff.infrastructure.models import StaffModel
from app.modules.staff.infrastructure.repository import SqlAlchemyStaffRepository
from app.shared.domain.exceptions import (
    AuthenticationError,
    DuplicateEntityError,
    EntityNotFoundError,
    ErrorCode,
    ValidationError,
)

router = APIRouter(tags=["Autenticación Móvil (Clientes & Personal)"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")

PHOTO_CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
MAX_PHOTO_SIZE_BYTES = 5 * 1024 * 1024  # 5MB, mismo límite que /site/uploads/image


# ============================================================
# SCHEMAS
# ============================================================


class RegisterClientRequest(BaseModel):
    """Registro de un cliente persona natural desde la app móvil."""

    email: EmailStr
    password: str = Field(min_length=8)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    document_type: Literal["dni", "pasaporte", "ruc"]
    document_number: str = Field(min_length=1, max_length=20)
    gender: Literal["masculino", "femenino"]
    birth_date: date
    phone: str = Field(min_length=1, max_length=20)
    address: str = Field(min_length=1)
    latitude: Decimal
    longitude: Decimal
    consent_given: bool

    def validate_consent(self) -> None:
        if not self.consent_given:
            raise AuthenticationError("Debe aceptar el consentimiento de datos para registrarse")


class MobileAuthResponse(BaseModel):
    """Respuesta de login/registro para cliente o personal."""

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"  # noqa: S105
    role: Literal["client", "staff"]
    id: str
    name: str


class MobileLoginRequest(BaseModel):
    email: EmailStr
    password: str


class MobileForgotPasswordRequest(BaseModel):
    email: EmailStr


class MessageResponse(BaseModel):
    message: str


class DeviceTokenRequest(BaseModel):
    token: str = Field(min_length=1)
    platform: Literal["ios", "android", "web"]


class DeviceTokenResponse(BaseModel):
    id: UUID
    token: str
    platform: str


_GENERIC_FORGOT_MESSAGE = (
    "Si el correo está registrado, recibirás instrucciones para restablecer tu contraseña."
)


# ============================================================
# HELPERS
# ============================================================


async def _issue_tokens(
    *, subject: UUID, role: Literal["client", "staff"], session: DbSession, settings: AppSettings
) -> tuple[str, str]:
    access_token = create_access_token(subject=subject, role=role, settings=settings)
    refresh_token, expires_at = create_refresh_token(subject=subject, role=role, settings=settings)

    refresh_row = RefreshTokenModel(
        token_hash=hash_token(refresh_token),
        expires_at=expires_at,
        **{f"{role}_id": subject},
    )
    session.add(refresh_row)
    await session.flush()

    return access_token, refresh_token


async def _create_and_send_reset_token(
    *, owner_field: str, owner_id: UUID, email: str, name: str, session: DbSession
) -> None:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    expires_at = datetime.now(UTC) + timedelta(hours=1)

    await session.execute(
        update(PasswordResetTokenModel)
        .where(
            and_(
                getattr(PasswordResetTokenModel, owner_field) == owner_id,
                PasswordResetTokenModel.used_at.is_(None),
            )
        )
        .values(used_at=datetime.now(UTC))
    )

    reset_token = PasswordResetTokenModel(
        token_hash=token_hash,
        method="link",
        email=email,
        expires_at=expires_at,
        **{owner_field: owner_id},
    )
    session.add(reset_token)
    await session.flush()

    email_service = EmailService()
    msg = email_service.build_reset_link_email(name, raw_token)
    msg.to = email
    await email_service.send(msg)


# ============================================================
# CLIENT ENDPOINTS
# ============================================================


@router.post(
    "/auth/client/register",
    response_model=MobileAuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar cliente (app móvil)",
)
async def register_client(
    body: RegisterClientRequest, session: DbSession, settings: AppSettings
) -> MobileAuthResponse:
    body.validate_consent()

    email = body.email.strip().lower()
    existing = await session.execute(
        select(ClientModel).where(
            and_(ClientModel.email == email, ClientModel.deleted_at.is_(None))
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise DuplicateEntityError("cliente", "email", email)

    password_hash = bcrypt.hashpw(body.password.encode("utf-8"), bcrypt.gensalt(12)).decode("utf-8")

    client = ClientModel(
        organization_id=DEFAULT_ORG,
        client_type="persona_natural",
        email=email,
        password_hash=password_hash,
        phone=body.phone,
        address=body.address,
        latitude=body.latitude,
        longitude=body.longitude,
        origin="app",
        document_type=body.document_type,
        document_number=body.document_number,
        first_name=body.first_name,
        last_name=body.last_name,
        gender=body.gender,
        birth_date=body.birth_date,
        consent_given=True,
        consent_given_at=datetime.now(UTC),
    )
    session.add(client)
    await session.flush()

    access_token, refresh_token = await _issue_tokens(
        subject=client.id, role="client", session=session, settings=settings
    )
    return MobileAuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        role="client",
        id=str(client.id),
        name=f"{client.first_name} {client.last_name}",
    )


@router.post(
    "/auth/client/login",
    response_model=MobileAuthResponse,
    summary="Login de cliente (app móvil)",
)
async def login_client(
    body: MobileLoginRequest, session: DbSession, settings: AppSettings
) -> MobileAuthResponse:
    email = body.email.strip().lower()
    result = await session.execute(
        select(ClientModel).where(
            and_(ClientModel.email == email, ClientModel.deleted_at.is_(None))
        )
    )
    client = result.scalar_one_or_none()
    if client is None or client.password_hash is None:
        raise AuthenticationError("Credenciales inválidas")
    if not client.is_active:
        raise AuthenticationError("Cuenta inactiva")
    if is_locked(client):
        raise AuthenticationError(
            "Cuenta bloqueada por múltiples intentos fallidos. Intente de nuevo en 15 minutos."
        )
    if not bcrypt.checkpw(body.password.encode("utf-8"), client.password_hash.encode("utf-8")):
        record_failed_attempt(
            client,
            max_attempts=settings.max_login_attempts,
            lockout_minutes=settings.lockout_duration_minutes,
        )
        # Commit explícito: si solo hacemos flush(), el rollback automático de
        # get_db_session() al propagar la excepción descarta el contador.
        await session.commit()
        raise AuthenticationError("Credenciales inválidas")

    record_successful_login(client)
    await session.flush()

    access_token, refresh_token = await _issue_tokens(
        subject=client.id, role="client", session=session, settings=settings
    )
    return MobileAuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        role="client",
        id=str(client.id),
        name=(
            f"{client.first_name or ''} {client.last_name or ''}".strip()
            or client.business_name
            or ""
        ),
    )


@router.post(
    "/auth/client/forgot-password",
    response_model=MessageResponse,
    summary="Solicitar recuperación de contraseña (cliente)",
)
async def forgot_password_client(
    body: MobileForgotPasswordRequest, session: DbSession
) -> MessageResponse:
    email = body.email.strip().lower()
    result = await session.execute(
        select(ClientModel).where(
            and_(
                ClientModel.email == email,
                ClientModel.deleted_at.is_(None),
                ClientModel.is_active.is_(True),
            )
        )
    )
    client = result.scalar_one_or_none()
    if client is not None:
        name = f"{client.first_name or ''} {client.last_name or ''}".strip() or "Cliente ICN"
        await _create_and_send_reset_token(
            owner_field="client_id",
            owner_id=client.id,
            email=client.email,
            name=name,
            session=session,
        )
    return MessageResponse(message=_GENERIC_FORGOT_MESSAGE)


# ============================================================
# STAFF ENDPOINTS
# ============================================================


@router.post(
    "/auth/staff/login",
    response_model=MobileAuthResponse,
    summary="Login de personal (app móvil)",
)
async def login_staff(
    body: MobileLoginRequest, session: DbSession, settings: AppSettings
) -> MobileAuthResponse:
    email = body.email.strip().lower()
    result = await session.execute(
        select(StaffModel).where(and_(StaffModel.email == email, StaffModel.deleted_at.is_(None)))
    )
    staff = result.scalar_one_or_none()
    if staff is None or staff.password_hash is None:
        raise AuthenticationError("Credenciales inválidas")
    if not staff.is_active:
        raise AuthenticationError("Cuenta inactiva")
    if is_locked(staff):
        raise AuthenticationError(
            "Cuenta bloqueada por múltiples intentos fallidos. Intente de nuevo en 15 minutos."
        )
    if not bcrypt.checkpw(body.password.encode("utf-8"), staff.password_hash.encode("utf-8")):
        record_failed_attempt(
            staff,
            max_attempts=settings.max_login_attempts,
            lockout_minutes=settings.lockout_duration_minutes,
        )
        # Commit explícito: si solo hacemos flush(), el rollback automático de
        # get_db_session() al propagar la excepción descarta el contador.
        await session.commit()
        raise AuthenticationError("Credenciales inválidas")

    record_successful_login(staff)
    await session.flush()

    access_token, refresh_token = await _issue_tokens(
        subject=staff.id, role="staff", session=session, settings=settings
    )
    return MobileAuthResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        role="staff",
        id=str(staff.id),
        name=f"{staff.first_name} {staff.last_name}",
    )


@router.post(
    "/auth/staff/forgot-password",
    response_model=MessageResponse,
    summary="Solicitar recuperación de contraseña (personal)",
)
async def forgot_password_staff(
    body: MobileForgotPasswordRequest, session: DbSession
) -> MessageResponse:
    email = body.email.strip().lower()
    result = await session.execute(
        select(StaffModel).where(
            and_(
                StaffModel.email == email,
                StaffModel.deleted_at.is_(None),
                StaffModel.is_active.is_(True),
            )
        )
    )
    staff = result.scalar_one_or_none()
    if staff is not None:
        await _create_and_send_reset_token(
            owner_field="staff_id",
            owner_id=staff.id,
            email=staff.email,
            name=f"{staff.first_name} {staff.last_name}",
            session=session,
        )
    return MessageResponse(message=_GENERIC_FORGOT_MESSAGE)


# ============================================================
# PROFILE (cliente o personal — un solo endpoint por rol)
# ============================================================


class UpdateMyProfileRequest(BaseModel):
    """Campos de contacto/ubicación editables por el propio dueño del token.

    Identidad (nombre/documento), email y datos administrativos (tarifa,
    cuenta bancaria, permisos) no son editables desde `/me/profile`.
    """

    phone: str | None = None
    landline: str | None = None  # solo aplica a cliente
    address: str | None = None
    address_reference: str | None = None
    latitude: float | None = None  # solo aplica a cliente
    longitude: float | None = None  # solo aplica a cliente


@router.get(
    "/me/profile",
    response_model=ClientDetailResponse | StaffDetailResponse,
    summary="Ver mi perfil (cliente o personal)",
    description="Un solo endpoint — la forma de la respuesta depende del `role` del token.",
)
async def get_my_profile(
    principal: CurrentPrincipal, session: DbSession
) -> ClientDetailResponse | StaffDetailResponse:
    if principal.role == "client":
        repo = SqlAlchemyClientRepository(session)
        client = await repo.get_by_id(principal.id)
        if client is None:
            raise EntityNotFoundError("Client", str(principal.id))
        patient_repo = SqlAlchemyPatientRepository(session)
        client.patients = await patient_repo.list_by_client(principal.id)
        return _client_to_detail(client)

    staff_repo = SqlAlchemyStaffRepository(session)
    staff = await staff_repo.get_by_id(principal.id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(principal.id))
    return _to_detail(staff)


@router.patch(
    "/me/profile",
    response_model=ClientDetailResponse | StaffDetailResponse,
    summary="Actualizar mi perfil (cliente o personal)",
)
async def update_my_profile(
    body: UpdateMyProfileRequest, principal: CurrentPrincipal, session: DbSession
) -> ClientDetailResponse | StaffDetailResponse:
    if principal.role == "client":
        repo = SqlAlchemyClientRepository(session)
        client = await repo.get_by_id(principal.id)
        if client is None:
            raise EntityNotFoundError("Client", str(principal.id))
        if body.phone is not None:
            client.phone = body.phone
        if body.landline is not None:
            client.landline = body.landline
        if body.address is not None:
            client.address = body.address
        if body.address_reference is not None:
            client.address_reference = body.address_reference
        if body.latitude is not None:
            client.latitude = body.latitude
        if body.longitude is not None:
            client.longitude = body.longitude
        saved = await repo.save(client)
        patient_repo = SqlAlchemyPatientRepository(session)
        saved.patients = await patient_repo.list_by_client(principal.id)
        return _client_to_detail(saved)

    staff_repo = SqlAlchemyStaffRepository(session)
    staff = await staff_repo.get_by_id(principal.id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(principal.id))
    if body.phone is not None:
        staff.phone = body.phone
    if body.address is not None:
        staff.address = body.address
    if body.address_reference is not None:
        staff.address_reference = body.address_reference
    saved = await staff_repo.save(staff)
    return _to_detail(saved)


class UploadProfilePhotoResponse(BaseModel):
    url: str


@router.post(
    "/me/profile/photo",
    response_model=ClientDetailResponse | StaffDetailResponse,
    summary="Subir mi foto de perfil (cliente o personal)",
    description=(
        "Sube una foto (JPEG, PNG o WEBP; máx. 5MB) y la guarda como `photo_url` del "
        "perfil propio. `photo_url` NO se puede setear vía `PATCH /me/profile` con una "
        "URL arbitraria — la única forma de cambiar la foto es subiendo un archivo real "
        "por acá, validado en tipo y tamaño."
    ),
)
async def upload_my_profile_photo(
    principal: CurrentPrincipal,
    session: DbSession,
    file: UploadFile = File(...),
) -> ClientDetailResponse | StaffDetailResponse:
    if file.content_type not in PHOTO_CONTENT_TYPES:
        raise ValidationError(
            f"Tipo de archivo no permitido: '{file.content_type}'. Use JPEG, PNG o WEBP."
        )

    content = await file.read()
    if len(content) > MAX_PHOTO_SIZE_BYTES:
        raise ValidationError("El archivo excede el tamaño máximo permitido (5MB).")

    extension = PHOTO_CONTENT_TYPES[file.content_type]
    path = f"profile-photos/{principal.role}/{principal.id}/{uuid4()}.{extension}"

    storage = SupabaseStorage(bucket=get_settings().supabase_images_bucket)
    url = await storage.upload(content, path, file.content_type)

    if principal.role == "client":
        client_repo = SqlAlchemyClientRepository(session)
        await client_repo.update_photo(principal.id, url)
        client = await client_repo.get_by_id(principal.id)
        if client is None:
            raise EntityNotFoundError("Client", str(principal.id))
        patient_repo = SqlAlchemyPatientRepository(session)
        client.patients = await patient_repo.list_by_client(principal.id)
        return _client_to_detail(client)

    staff_repo = SqlAlchemyStaffRepository(session)
    await staff_repo.update_photo(principal.id, url)
    staff = await staff_repo.get_by_id(principal.id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(principal.id))
    return _to_detail(staff)


@router.delete(
    "/me/profile/photo",
    response_model=ClientDetailResponse | StaffDetailResponse,
    summary="Quitar mi foto de perfil (cliente o personal)",
    description="Vuelve al avatar genérico. No borra el archivo de Storage, solo el `photo_url` del perfil.",
)
async def delete_my_profile_photo(
    principal: CurrentPrincipal, session: DbSession
) -> ClientDetailResponse | StaffDetailResponse:
    if principal.role == "client":
        client_repo = SqlAlchemyClientRepository(session)
        await client_repo.update_photo(principal.id, None)
        client = await client_repo.get_by_id(principal.id)
        if client is None:
            raise EntityNotFoundError("Client", str(principal.id))
        patient_repo = SqlAlchemyPatientRepository(session)
        client.patients = await patient_repo.list_by_client(principal.id)
        return _client_to_detail(client)

    staff_repo = SqlAlchemyStaffRepository(session)
    await staff_repo.update_photo(principal.id, None)
    staff = await staff_repo.get_by_id(principal.id)
    if staff is None:
        raise EntityNotFoundError("Staff", str(principal.id))
    return _to_detail(staff)


# ============================================================
# DEVICE TOKENS (push)
# ============================================================


@router.post(
    "/me/devices",
    response_model=DeviceTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar device token para push (cliente o personal)",
)
async def register_device(
    body: DeviceTokenRequest, principal: CurrentPrincipal, session: DbSession
) -> DeviceTokenResponse:
    owner_field = f"{principal.role}_id"

    existing = await session.execute(
        select(DeviceTokenModel).where(DeviceTokenModel.token == body.token)
    )
    device = existing.scalar_one_or_none()
    if device is not None:
        device.platform = body.platform
        setattr(device, owner_field, principal.id)
    else:
        device = DeviceTokenModel(
            token=body.token, platform=body.platform, **{owner_field: principal.id}
        )
        session.add(device)
    await session.flush()

    return DeviceTokenResponse(id=device.id, token=device.token, platform=device.platform)


@router.delete(
    "/me/devices/{token}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar device token (cliente o personal)",
)
async def delete_device(token: str, principal: CurrentPrincipal, session: DbSession) -> None:
    owner_field = f"{principal.role}_id"
    result = await session.execute(
        select(DeviceTokenModel).where(
            and_(
                DeviceTokenModel.token == token,
                getattr(DeviceTokenModel, owner_field) == principal.id,
            )
        )
    )
    device = result.scalar_one_or_none()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": ErrorCode.NOT_FOUND, "message": "Device token no encontrado"},
        )
    await session.delete(device)
    await session.flush()
