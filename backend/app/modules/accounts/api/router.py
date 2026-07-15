"""
Accounts Module — API Router.

Endpoints:
  AUTH:
  POST   /api/v1/auth/login              → Iniciar sesión
  POST   /api/v1/auth/refresh            → Renovar sesión (admin/cliente/personal)
  POST   /api/v1/auth/logout             → Cerrar sesión (revoca refresh de cliente/personal)
  GET    /api/v1/auth/me                 → Perfil del admin autenticado
  PATCH  /api/v1/auth/me/password        → Cambiar contraseña (logueado)
  POST   /api/v1/auth/forgot-password    → Solicitar reset de contraseña
  POST   /api/v1/auth/reset-password     → Verificar token y cambiar contraseña

  ADMINS:
  GET    /api/v1/admins                  → Listar administradores
  POST   /api/v1/admins                  → Crear administrador
  GET    /api/v1/admins/{id}             → Ver un administrador
  PATCH  /api/v1/admins/{id}             → Actualizar administrador
  DELETE /api/v1/admins/{id}             → Eliminar administrador (soft delete)
  PUT    /api/v1/admins/{id}/permisos    → Asignar permisos completos
  GET    /api/v1/modules                 → Listar módulos disponibles
"""

from uuid import UUID

from fastapi import APIRouter, Depends, status
from jose import JWTError, jwt
from pydantic import BaseModel, EmailStr, Field

from app.api.dependencies import AppSettings, CurrentAdminId, DbSession, PermissionChecker
from app.modules.accounts.application.use_cases.admin_crud import (
    CreateAdminInput,
    CreateAdminUseCase,
    ListAdminsUseCase,
    SoftDeleteAdminUseCase,
    UpdateAdminInput,
    UpdateAdminUseCase,
)
from app.modules.accounts.application.use_cases.login import LoginResult, LoginUseCase
from app.modules.accounts.application.use_cases.password import (
    ChangePasswordUseCase,
    ForgotPasswordUseCase,
    RefreshTokenUseCase,
    ResetPasswordUseCase,
)
from app.modules.accounts.application.use_cases.permissions import (
    PermissionAssignment,
    SetAdminPermissionsUseCase,
)
from app.modules.accounts.infrastructure.repository import SqlAlchemyAdminRepository
from app.modules.mobile_auth.refresh import MobileRefreshTokenUseCase
from app.shared.domain.exceptions import AuthenticationError, EntityNotFoundError

router = APIRouter(tags=["Autenticación & Administradores"])

# ============================================================
# SCHEMAS
# ============================================================

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


class LoginRequest(BaseModel):
    """Credenciales de login."""

    email: EmailStr
    password: str
    organization_id: UUID = DEFAULT_ORG


class LoginResponse(BaseModel):
    """Respuesta exitosa de login con tokens y permisos."""

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"  # noqa: S105
    admin_id: str
    admin_name: str
    permissions: list[dict[str, object]]


class AdminSummary(BaseModel):
    """Admin en listados (sin datos sensibles)."""

    id: UUID
    email: str
    first_name: str
    last_name: str
    is_active: bool
    last_login_at: str | None = None


class AdminDetail(AdminSummary):
    """Admin con permisos completos."""

    permissions: list[dict[str, object]] = []


class RefreshRequest(BaseModel):
    """Token de refresh para renovar sesión."""

    refresh_token: str


class RefreshResponse(BaseModel):
    """Nuevo access token. `refresh_token` solo viene poblado para staff/client
    (rotación); el refresh de admin es stateless y no rota."""

    access_token: str
    refresh_token: str | None = None
    token_type: str = "Bearer"  # noqa: S105


class LogoutRequest(BaseModel):
    """Refresh token a revocar (logout)."""

    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    """Solicitud de reset de contraseña."""

    email: EmailStr
    method: str = Field(
        default="link",
        description="'link' para backoffice (email con enlace, 1h) "
        "o 'otp' para app móvil (código 6 dígitos, 10min)",
    )


class ResetPasswordRequest(BaseModel):
    """Verificar token/OTP y establecer nueva contraseña."""

    token: str = Field(description="Token del link o código OTP de 6 dígitos")
    new_password: str = Field(min_length=8)


class ChangePasswordRequest(BaseModel):
    """Cambiar contraseña estando logueado."""

    current_password: str
    new_password: str = Field(min_length=8)


class MessageResponse(BaseModel):
    """Respuesta genérica con mensaje."""

    message: str


class CreateAdminRequest(BaseModel):
    """Datos para crear un nuevo administrador."""

    email: EmailStr
    password: str = Field(min_length=8, description="Mínimo 8 caracteres")
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)


class UpdateAdminRequest(BaseModel):
    """Campos actualizables de un admin (todos opcionales)."""

    email: EmailStr | None = None
    password: str | None = Field(default=None, min_length=8)
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    is_active: bool | None = None


class PermissionItem(BaseModel):
    """Un permiso individual por módulo."""

    module_code: str
    can_view: bool = False
    can_create: bool = False
    can_edit: bool = False
    can_delete: bool = False


class SetPermissionsRequest(BaseModel):
    """Lista completa de permisos a asignar."""

    permissions: list[PermissionItem]


class ModuleResponse(BaseModel):
    """Módulo disponible en el sistema."""

    code: str
    display_name: str
    section: str


# ============================================================
# AUTH ENDPOINTS
# ============================================================


@router.post(
    "/auth/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="Iniciar sesión",
    description=(
        "Autentica un administrador con email y contraseña.\n\n"
        "**Seguridad:**\n"
        "- Bloquea la cuenta tras 5 intentos fallidos (15 min).\n"
        "- Retorna JWT access token (15 min) + refresh token (7 días).\n"
        "- Incluye lista completa de permisos del admin.\n\n"
        "**Credenciales de demo:** `admin@icn.pe` / `Demo1234!`"
    ),
)
async def login(body: LoginRequest, session: DbSession, settings: AppSettings) -> LoginResponse:
    repo = SqlAlchemyAdminRepository(session)
    use_case = LoginUseCase(admin_repo=repo, settings=settings)
    try:
        result: LoginResult = await use_case.execute(
            email=body.email,
            password=body.password,
            organization_id=body.organization_id,
        )
    except AuthenticationError:
        # Commit explícito: el use case ya hizo flush() del intento fallido
        # (contador/bloqueo), pero solo flush() se pierde en el rollback
        # automático de get_db_session() al propagar la excepción.
        await session.commit()
        raise
    return LoginResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        token_type=result.token_type,
        admin_id=result.admin_id,
        admin_name=result.admin_name,
        permissions=result.permissions,
    )


@router.get(
    "/auth/me",
    response_model=AdminDetail,
    summary="Perfil del admin autenticado",
    description="Retorna datos y permisos del admin que posee el token.",
)
async def get_me(admin_id: CurrentAdminId, session: DbSession) -> AdminDetail:
    repo = SqlAlchemyAdminRepository(session)
    admin = await repo.get_by_id(admin_id)
    if admin is None:
        raise EntityNotFoundError("Admin", str(admin_id))
    return _admin_to_detail(admin)


@router.post(
    "/auth/refresh",
    response_model=RefreshResponse,
    summary="Renovar access token (admin, cliente o personal)",
    description=(
        "Renueva la sesión sin pedir credenciales otra vez. El comportamiento "
        "depende del claim `role` del refresh token:\n\n"
        "- **Admin** (sin `role`): stateless, 7 días, no rota — solo retorna "
        "un nuevo access token.\n"
        "- **Cliente/Personal** (`role=client|staff`): stateful, 30 días, "
        "**rota** en cada uso (retorna también un `refresh_token` nuevo; el "
        "anterior queda revocado)."
    ),
)
async def refresh_token(
    body: RefreshRequest, session: DbSession, settings: AppSettings
) -> RefreshResponse:
    try:
        unverified = jwt.get_unverified_claims(body.refresh_token)
    except JWTError as e:
        raise AuthenticationError("Refresh token inválido o expirado") from e

    role = unverified.get("role")
    if role in ("client", "staff"):
        try:
            payload = jwt.decode(
                body.refresh_token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
            )
        except JWTError as e:
            raise AuthenticationError("Refresh token inválido o expirado") from e
        if payload.get("type") != "refresh":
            raise AuthenticationError("Token no es de tipo refresh")

        mobile_use_case = MobileRefreshTokenUseCase(session=session, settings=settings)
        result = await mobile_use_case.execute(
            body.refresh_token, role=role, subject=payload["sub"]
        )
        return RefreshResponse(**result)

    use_case = RefreshTokenUseCase(settings=settings)
    result = use_case.execute(body.refresh_token)
    return RefreshResponse(**result)


@router.post(
    "/auth/logout",
    response_model=MessageResponse,
    summary="Cerrar sesión (revoca el refresh token)",
    description=(
        "Revoca el refresh token de cliente/personal (stateful) para que no "
        "pueda usarse de nuevo. **Limitación:** los refresh tokens de admin "
        "son stateless y no pueden revocarse server-side; el logout de admin "
        "es solo del lado del cliente (descartar el token localmente)."
    ),
)
async def logout(body: LogoutRequest, session: DbSession, settings: AppSettings) -> MessageResponse:
    try:
        unverified = jwt.get_unverified_claims(body.refresh_token)
    except JWTError:
        return MessageResponse(message="Sesión cerrada")

    if unverified.get("role") in ("client", "staff"):
        mobile_use_case = MobileRefreshTokenUseCase(session=session, settings=settings)
        await mobile_use_case.revoke(body.refresh_token)

    return MessageResponse(message="Sesión cerrada")


@router.post(
    "/auth/forgot-password",
    response_model=MessageResponse,
    summary="Solicitar recuperación de contraseña",
    description=(
        "Envía un email con link de reset (backoffice, 1 hora) o código OTP "
        "(app móvil, 10 minutos).\n\n"
        "**Seguridad:** nunca revela si el email existe o no."
    ),
)
async def forgot_password(
    body: ForgotPasswordRequest, session: DbSession, settings: AppSettings
) -> MessageResponse:
    use_case = ForgotPasswordUseCase(session=session, settings=settings)
    result = await use_case.execute(email=body.email, method=body.method)
    return MessageResponse(**result)


@router.post(
    "/auth/reset-password",
    response_model=MessageResponse,
    summary="Restablecer contraseña",
    description=(
        "Verifica el token (del link) o el código OTP y establece la nueva "
        "contraseña.\n\nEl token/OTP se invalida tras usarse."
    ),
)
async def reset_password(body: ResetPasswordRequest, session: DbSession) -> MessageResponse:
    use_case = ResetPasswordUseCase(session=session)
    result = await use_case.execute(token=body.token, new_password=body.new_password)
    return MessageResponse(**result)


@router.patch(
    "/auth/me/password",
    response_model=MessageResponse,
    summary="Cambiar contraseña (usuario logueado)",
    description=(
        "Cambia la contraseña del admin autenticado. "
        "Requiere la contraseña actual para confirmar identidad."
    ),
)
async def change_password(
    body: ChangePasswordRequest, admin_id: CurrentAdminId, session: DbSession
) -> MessageResponse:
    use_case = ChangePasswordUseCase(session=session)
    result = await use_case.execute(
        admin_id=admin_id,
        current_password=body.current_password,
        new_password=body.new_password,
    )
    return MessageResponse(**result)


# ============================================================
# ADMIN CRUD ENDPOINTS
# ============================================================


@router.get(
    "/admins",
    response_model=list[AdminSummary],
    summary="Listar administradores",
    description="Lista todos los administradores activos de la organización.",
    dependencies=[Depends(PermissionChecker("administradores", "view"))],
)
async def list_admins(session: DbSession) -> list[AdminSummary]:
    repo = SqlAlchemyAdminRepository(session)
    use_case = ListAdminsUseCase(admin_repo=repo)
    admins = await use_case.execute(DEFAULT_ORG)
    return [
        AdminSummary(
            id=a.id,
            email=a.email,
            first_name=a.first_name,
            last_name=a.last_name,
            is_active=a.is_active,
            last_login_at=a.last_login_at.isoformat() if a.last_login_at else None,
        )
        for a in admins
    ]


@router.post(
    "/admins",
    response_model=AdminDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Crear administrador",
    description=(
        "Crea un nuevo administrador. Requiere permiso `can_create` en "
        "`administradores`.\n\nEl admin creado no tendrá permisos hasta que "
        "se le asignen vía `PUT /admins/{id}/permisos`."
    ),
    dependencies=[Depends(PermissionChecker("administradores", "create"))],
)
async def create_admin(body: CreateAdminRequest, session: DbSession) -> AdminDetail:
    repo = SqlAlchemyAdminRepository(session)
    use_case = CreateAdminUseCase(admin_repo=repo)
    admin = await use_case.execute(
        CreateAdminInput(
            email=body.email,
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
            organization_id=DEFAULT_ORG,
        )
    )
    return _admin_to_detail(admin)


@router.get(
    "/admins/{admin_id}",
    response_model=AdminDetail,
    summary="Ver administrador",
    description="Retorna datos y permisos de un administrador específico.",
    dependencies=[Depends(PermissionChecker("administradores", "view"))],
)
async def get_admin(admin_id: UUID, session: DbSession) -> AdminDetail:
    repo = SqlAlchemyAdminRepository(session)
    admin = await repo.get_by_id(admin_id)
    if admin is None:
        raise EntityNotFoundError("Admin", str(admin_id))
    return _admin_to_detail(admin)


@router.patch(
    "/admins/{admin_id}",
    response_model=AdminDetail,
    summary="Actualizar administrador",
    description="Actualiza campos de un admin. Solo enviar los campos a modificar.",
    dependencies=[Depends(PermissionChecker("administradores", "edit"))],
)
async def update_admin(admin_id: UUID, body: UpdateAdminRequest, session: DbSession) -> AdminDetail:
    repo = SqlAlchemyAdminRepository(session)
    use_case = UpdateAdminUseCase(admin_repo=repo)
    admin = await use_case.execute(
        admin_id,
        UpdateAdminInput(
            first_name=body.first_name,
            last_name=body.last_name,
            email=body.email,
            password=body.password,
            is_active=body.is_active,
        ),
    )
    return _admin_to_detail(admin)


@router.delete(
    "/admins/{admin_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar administrador",
    description=(
        "Soft delete — marca `deleted_at` sin eliminar datos.\n"
        "El admin dejará de aparecer en listados y no podrá iniciar sesión."
    ),
    dependencies=[Depends(PermissionChecker("administradores", "delete"))],
)
async def delete_admin(admin_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyAdminRepository(session)
    use_case = SoftDeleteAdminUseCase(admin_repo=repo)
    await use_case.execute(admin_id)


# ============================================================
# PERMISSIONS ENDPOINTS
# ============================================================


@router.put(
    "/admins/{admin_id}/permisos",
    response_model=list[PermissionItem],
    summary="Asignar permisos a un administrador",
    description=(
        "Reemplaza TODOS los permisos del admin con los proporcionados.\n\n"
        "**Importante:** enviar la lista completa de permisos deseados. "
        "Los módulos no incluidos perderán acceso."
    ),
    dependencies=[Depends(PermissionChecker("administradores", "edit"))],
)
async def set_permissions(
    admin_id: UUID, body: SetPermissionsRequest, session: DbSession
) -> list[PermissionItem]:
    use_case = SetAdminPermissionsUseCase(session)
    assignments = [
        PermissionAssignment(
            module_code=p.module_code,
            can_view=p.can_view,
            can_create=p.can_create,
            can_edit=p.can_edit,
            can_delete=p.can_delete,
        )
        for p in body.permissions
    ]
    await use_case.execute(admin_id, assignments)
    return body.permissions


@router.get(
    "/modules",
    response_model=list[ModuleResponse],
    summary="Listar módulos del sistema",
    description=(
        "Retorna todos los módulos disponibles (Apps + Web).\n"
        "Útil para construir el formulario de asignación de permisos."
    ),
)
async def list_modules(session: DbSession) -> list[ModuleResponse]:
    from sqlalchemy import select

    from app.modules.accounts.infrastructure.models import ModuleModel

    result = await session.execute(select(ModuleModel).order_by(ModuleModel.sort_order))
    modules = result.scalars().all()
    return [
        ModuleResponse(code=m.code, display_name=m.display_name, section=m.section) for m in modules
    ]


# ============================================================
# HELPERS
# ============================================================


def _admin_to_detail(admin) -> AdminDetail:  # noqa: ANN001
    """Convierte entidad Admin a response DTO."""
    return AdminDetail(
        id=admin.id,
        email=admin.email,
        first_name=admin.first_name,
        last_name=admin.last_name,
        is_active=admin.is_active,
        last_login_at=(admin.last_login_at.isoformat() if admin.last_login_at else None),
        permissions=[
            {
                "module": p.module_code,
                "can_view": p.can_view,
                "can_create": p.can_create,
                "can_edit": p.can_edit,
                "can_delete": p.can_delete,
            }
            for p in admin.permissions
        ],
    )
