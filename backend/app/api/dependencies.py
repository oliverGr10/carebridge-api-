"""
API Layer — Dependencies (Dependency Injection).

Centraliza todas las dependencias inyectables de FastAPI (Depends()).
Principio: Composition Root — aquí se "cablea" qué implementación concreta
satisface cada puerto/interfaz abstracta del dominio.

Responsabilidades:
- Proveer sesión de DB
- Autenticar/decodificar JWT
- Verificar permisos por módulo/acción
- Rate limiting
"""

from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.infrastructure.db.session import get_db_session
from app.shared.domain.exceptions import ErrorCode

DbSession = Annotated[AsyncSession, Depends(get_db_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_admin_id(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: AppSettings,
) -> UUID:
    """
    Extrae y valida el admin_id del JWT en el header Authorization.

    Lanza 401 si:
    - No hay token
    - Token expirado
    - Token inválido
    - El subject no es un UUID válido
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": ErrorCode.MISSING_TOKEN, "message": "Token de autenticación requerido"},
        )

    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
        subject: str | None = payload.get("sub")
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": ErrorCode.INVALID_TOKEN, "message": "Token inválido"},
            )
        return UUID(subject)
    except (JWTError, ValueError) as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": ErrorCode.INVALID_TOKEN, "message": "Token inválido o expirado"},
        ) from e


CurrentAdminId = Annotated[UUID, Depends(get_current_admin_id)]


@dataclass
class Principal:
    """Identidad de un cliente o personal autenticado (app móvil)."""

    id: UUID
    role: Literal["client", "staff"]


async def get_current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: AppSettings,
) -> Principal:
    """
    Extrae y valida el principal (cliente o personal) del JWT móvil.

    A diferencia de `get_current_admin_id`, exige el claim `role` en
    ("client", "staff") — un token de admin (sin `role`) es rechazado aquí.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": ErrorCode.MISSING_TOKEN, "message": "Token de autenticación requerido"},
        )

    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
        )
        if payload.get("type") != "access":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": ErrorCode.INVALID_TOKEN, "message": "Token inválido"},
            )
        role = payload.get("role")
        if role not in ("client", "staff"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": ErrorCode.INVALID_TOKEN, "message": "Token no es de cliente/personal"},
            )
        subject: str | None = payload.get("sub")
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": ErrorCode.INVALID_TOKEN, "message": "Token inválido"},
            )
        return Principal(id=UUID(subject), role=role)
    except (JWTError, ValueError) as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": ErrorCode.INVALID_TOKEN, "message": "Token inválido o expirado"},
        ) from e


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]


VALID_ACTIONS = frozenset({"view", "create", "edit", "delete"})


class PermissionChecker:
    """
    Dependency inyectable para verificar permisos granulares.

    Uso en un endpoint:
        @router.get("/clients", dependencies=[Depends(PermissionChecker("clientes", "view"))])

    Verifica que el admin autenticado tenga el permiso can_{action}
    para el módulo especificado en admin_module_permissions.
    """

    def __init__(self, module_code: str, action: str) -> None:
        if action not in VALID_ACTIONS:
            raise ValueError(f"Action must be one of {VALID_ACTIONS}, got '{action}'")
        self.module_code = module_code
        self.action = action

    async def __call__(
        self,
        admin_id: CurrentAdminId,
        session: DbSession,
    ) -> None:
        from sqlalchemy import and_, select

        from app.modules.accounts.infrastructure.models import (
            AdminModulePermissionModel,
            ModuleModel,
        )

        stmt = (
            select(AdminModulePermissionModel)
            .join(ModuleModel, ModuleModel.id == AdminModulePermissionModel.module_id)
            .where(
                and_(
                    AdminModulePermissionModel.admin_id == admin_id,
                    ModuleModel.code == self.module_code,
                )
            )
        )
        result = await session.execute(stmt)
        permission = result.scalar_one_or_none()

        if permission is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": ErrorCode.FORBIDDEN,
                    "message": f"No tiene permiso para '{self.action}' en '{self.module_code}'",
                },
            )

        has_permission = getattr(permission, f"can_{self.action}", False)
        if not has_permission:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": ErrorCode.FORBIDDEN,
                    "message": f"No tiene permiso para '{self.action}' en '{self.module_code}'",
                },
            )


class AnyPermissionChecker:
    """
    Como PermissionChecker, pero autoriza si el admin tiene el permiso en
    CUALQUIERA de los pares (module_code, action) dados.

    Útil para endpoints compartidos entre varios módulos (p.ej. subir una
    imagen que puede usarse en banners, historias, servicios web o testimonios).
    """

    def __init__(self, module_actions: list[tuple[str, str]]) -> None:
        for _, action in module_actions:
            if action not in VALID_ACTIONS:
                raise ValueError(f"Action must be one of {VALID_ACTIONS}, got '{action}'")
        self.module_actions = module_actions

    async def __call__(
        self,
        admin_id: CurrentAdminId,
        session: DbSession,
    ) -> None:
        from sqlalchemy import select

        from app.modules.accounts.infrastructure.models import (
            AdminModulePermissionModel,
            ModuleModel,
        )

        module_codes = [module_code for module_code, _ in self.module_actions]
        stmt = (
            select(AdminModulePermissionModel, ModuleModel.code)
            .join(ModuleModel, ModuleModel.id == AdminModulePermissionModel.module_id)
            .where(
                AdminModulePermissionModel.admin_id == admin_id,
                ModuleModel.code.in_(module_codes),
            )
        )
        result = await session.execute(stmt)
        permission_by_module = {code: perm for perm, code in result.all()}

        for module_code, action in self.module_actions:
            perm = permission_by_module.get(module_code)
            if perm is not None and getattr(perm, f"can_{action}", False):
                return

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": ErrorCode.FORBIDDEN,
                "message": "No tiene permiso para esta acción en ninguno de los módulos requeridos",
            },
        )
