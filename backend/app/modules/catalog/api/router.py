"""
Catalog Module — API Router.

Endpoints:
  CATEGORÍAS:
  GET    /api/v1/catalog/categories                → Listar categorías (con servicios anidados)
  POST   /api/v1/catalog/categories                → Crear categoría
  PATCH  /api/v1/catalog/categories/{id}           → Actualizar categoría
  DELETE /api/v1/catalog/categories/{id}           → Soft delete

  SERVICIOS:
  GET    /api/v1/catalog/categories/{id}/services          → Listar servicios de una categoría
  POST   /api/v1/catalog/categories/{id}/services          → Crear servicio
  PATCH  /api/v1/catalog/services/{id}                     → Actualizar servicio
  DELETE /api/v1/catalog/services/{id}                     → Soft delete

  TIPOS DE SERVICIO:
  GET    /api/v1/catalog/services/{id}/types               → Listar tipos de un servicio
  POST   /api/v1/catalog/services/{id}/types               → Crear tipo de servicio
  GET    /api/v1/catalog/service-types/{id}                → Ver tipo de servicio
  PATCH  /api/v1/catalog/service-types/{id}                → Actualizar tipo
  DELETE /api/v1/catalog/service-types/{id}                → Soft delete

  CATÁLOGO COMPLETO:
  GET    /api/v1/catalog/tree              → Árbol completo (cat→svc→tipos)
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.dependencies import CurrentPrincipal, DbSession, PermissionChecker
from app.modules.catalog.domain.entities import (
    Profession,
    Service,
    ServiceCategory,
    ServiceLevel,
    ServiceType,
)
from app.modules.catalog.infrastructure.repository import SqlAlchemyCatalogRepository
from app.shared.domain.exceptions import EntityNotFoundError, ErrorCode

router = APIRouter(prefix="/catalog", tags=["Catálogo de Servicios"])

# Sin prefijo — para exponer rutas `/me/*` literales (convención del proyecto,
# ver app/modules/mobile_auth/api/router.py). Se registra aparte en v1/router.py.
me_router = APIRouter(tags=["Catálogo de Servicios"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


# ============================================================
# SCHEMAS
# ============================================================


class CategoryRequest(BaseModel):
    name: str = Field(max_length=255)
    is_active: bool = True
    sort_order: int = 0


class CategoryResponse(BaseModel):
    id: UUID
    name: str
    is_active: bool
    sort_order: int


class ServiceRequest(BaseModel):
    name: str = Field(max_length=255)
    is_active: bool = True
    sort_order: int = 0


class ServiceResponse(BaseModel):
    id: UUID
    category_id: UUID
    name: str
    is_active: bool
    sort_order: int


class ServiceTypeRequest(BaseModel):
    name: str = Field(max_length=255)
    description: str | None = None
    price: float | None = None
    profession: str = Field(description="enfermera | tecnico")
    level: str = Field(description="nivel_1 | nivel_2 | nivel_3")
    sunday_surcharge_percent: float = 0.0
    requires_material: bool = False
    requires_substance: bool = False
    is_active: bool = True
    sort_order: int = 0


class ServiceTypeResponse(BaseModel):
    id: UUID
    service_id: UUID
    name: str
    description: str | None = None
    price: float | None = None
    profession: str
    level: str
    sunday_surcharge_percent: float
    requires_material: bool
    requires_substance: bool
    is_active: bool


class ServiceWithTypes(ServiceResponse):
    service_types: list[ServiceTypeResponse] = []


class CategoryTree(CategoryResponse):
    services: list[ServiceWithTypes] = []


# ============================================================
# TREE (catálogo completo)
# ============================================================


@router.get(
    "/tree",
    response_model=list[CategoryTree],
    summary="Catálogo completo (árbol)",
    description="Retorna categorías → servicios → tipos de servicio en estructura anidada.",
    dependencies=[Depends(PermissionChecker("servicios", "view"))],
)
async def get_catalog_tree(session: DbSession) -> list[CategoryTree]:
    repo = SqlAlchemyCatalogRepository(session)
    categories = await repo.list_categories(DEFAULT_ORG)
    return [_cat_to_tree(cat) for cat in categories]


# ============================================================
# CATEGORIES
# ============================================================


@router.get(
    "/categories",
    response_model=list[CategoryResponse],
    summary="Listar categorías",
    dependencies=[Depends(PermissionChecker("servicios", "view"))],
)
async def list_categories(session: DbSession) -> list[CategoryResponse]:
    repo = SqlAlchemyCatalogRepository(session)
    cats = await repo.list_categories(DEFAULT_ORG)
    return [
        CategoryResponse(id=c.id, name=c.name, is_active=c.is_active, sort_order=c.sort_order)
        for c in cats
    ]


@router.post(
    "/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear categoría",
    dependencies=[Depends(PermissionChecker("servicios", "create"))],
)
async def create_category(body: CategoryRequest, session: DbSession) -> CategoryResponse:
    repo = SqlAlchemyCatalogRepository(session)
    cat = ServiceCategory(
        organization_id=DEFAULT_ORG,
        name=body.name,
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    saved = await repo.save_category(cat, is_new=True)
    return CategoryResponse(
        id=saved.id, name=saved.name, is_active=saved.is_active, sort_order=saved.sort_order
    )


@router.patch(
    "/categories/{category_id}",
    response_model=CategoryResponse,
    summary="Actualizar categoría",
    dependencies=[Depends(PermissionChecker("servicios", "edit"))],
)
async def update_category(
    category_id: UUID, body: CategoryRequest, session: DbSession
) -> CategoryResponse:
    repo = SqlAlchemyCatalogRepository(session)
    cat = await repo.get_category(category_id)
    if cat is None:
        raise EntityNotFoundError("ServiceCategory", str(category_id))
    cat.name = body.name
    cat.is_active = body.is_active
    cat.sort_order = body.sort_order
    saved = await repo.save_category(cat)
    return CategoryResponse(
        id=saved.id, name=saved.name, is_active=saved.is_active, sort_order=saved.sort_order
    )


@router.delete(
    "/categories/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar categoría",
    dependencies=[Depends(PermissionChecker("servicios", "delete"))],
)
async def delete_category(category_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyCatalogRepository(session)
    await repo.delete_category(category_id)


# ============================================================
# SERVICES
# ============================================================


@router.get(
    "/categories/{category_id}/services",
    response_model=list[ServiceResponse],
    summary="Listar servicios de una categoría",
    dependencies=[Depends(PermissionChecker("servicios", "view"))],
)
async def list_services(category_id: UUID, session: DbSession) -> list[ServiceResponse]:
    repo = SqlAlchemyCatalogRepository(session)
    services = await repo.list_services(category_id)
    return [
        ServiceResponse(
            id=s.id,
            category_id=s.category_id,
            name=s.name,
            is_active=s.is_active,
            sort_order=s.sort_order,
        )
        for s in services
    ]


@router.post(
    "/categories/{category_id}/services",
    response_model=ServiceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear servicio",
    dependencies=[Depends(PermissionChecker("servicios", "create"))],
)
async def create_service(
    category_id: UUID, body: ServiceRequest, session: DbSession
) -> ServiceResponse:
    repo = SqlAlchemyCatalogRepository(session)
    svc = Service(
        category_id=category_id,
        name=body.name,
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    saved = await repo.save_service(svc, DEFAULT_ORG)
    return ServiceResponse(
        id=saved.id,
        category_id=saved.category_id,
        name=saved.name,
        is_active=saved.is_active,
        sort_order=saved.sort_order,
    )


@router.patch(
    "/services/{service_id}",
    response_model=ServiceResponse,
    summary="Actualizar servicio",
    dependencies=[Depends(PermissionChecker("servicios", "edit"))],
)
async def update_service(
    service_id: UUID, body: ServiceRequest, session: DbSession
) -> ServiceResponse:
    repo = SqlAlchemyCatalogRepository(session)
    svc = await repo.get_service(service_id)
    if svc is None:
        raise EntityNotFoundError("Service", str(service_id))
    svc.name = body.name
    svc.is_active = body.is_active
    svc.sort_order = body.sort_order
    saved = await repo.save_service(svc, DEFAULT_ORG)
    return ServiceResponse(
        id=saved.id,
        category_id=saved.category_id,
        name=saved.name,
        is_active=saved.is_active,
        sort_order=saved.sort_order,
    )


@router.delete(
    "/services/{service_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar servicio",
    dependencies=[Depends(PermissionChecker("servicios", "delete"))],
)
async def delete_service(service_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyCatalogRepository(session)
    await repo.delete_service(service_id)


# ============================================================
# SERVICE TYPES
# ============================================================


@router.get(
    "/services/{service_id}/types",
    response_model=list[ServiceTypeResponse],
    summary="Listar tipos de servicio",
    dependencies=[Depends(PermissionChecker("servicios", "view"))],
)
async def list_service_types(service_id: UUID, session: DbSession) -> list[ServiceTypeResponse]:
    repo = SqlAlchemyCatalogRepository(session)
    types = await repo.list_service_types(service_id)
    return [_st_response(t) for t in types]


@router.post(
    "/services/{service_id}/types",
    response_model=ServiceTypeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear tipo de servicio",
    dependencies=[Depends(PermissionChecker("servicios", "create"))],
)
async def create_service_type(
    service_id: UUID, body: ServiceTypeRequest, session: DbSession
) -> ServiceTypeResponse:
    repo = SqlAlchemyCatalogRepository(session)
    st = ServiceType(
        service_id=service_id,
        name=body.name,
        description=body.description,
        price=body.price,
        profession=Profession(body.profession),
        level=ServiceLevel(body.level),
        sunday_surcharge_percent=body.sunday_surcharge_percent,
        requires_material=body.requires_material,
        requires_substance=body.requires_substance,
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    saved = await repo.save_service_type(st, DEFAULT_ORG)
    return _st_response(saved)


@router.get(
    "/service-types/{service_type_id}",
    response_model=ServiceTypeResponse,
    summary="Ver tipo de servicio",
    dependencies=[Depends(PermissionChecker("servicios", "view"))],
)
async def get_service_type(service_type_id: UUID, session: DbSession) -> ServiceTypeResponse:
    repo = SqlAlchemyCatalogRepository(session)
    st = await repo.get_service_type(service_type_id)
    if st is None:
        raise EntityNotFoundError("ServiceType", str(service_type_id))
    return _st_response(st)


@router.patch(
    "/service-types/{service_type_id}",
    response_model=ServiceTypeResponse,
    summary="Actualizar tipo de servicio",
    dependencies=[Depends(PermissionChecker("servicios", "edit"))],
)
async def update_service_type(
    service_type_id: UUID, body: ServiceTypeRequest, session: DbSession
) -> ServiceTypeResponse:
    repo = SqlAlchemyCatalogRepository(session)
    st = await repo.get_service_type(service_type_id)
    if st is None:
        raise EntityNotFoundError("ServiceType", str(service_type_id))
    st.name = body.name
    st.description = body.description
    st.price = body.price
    st.profession = Profession(body.profession)
    st.level = ServiceLevel(body.level)
    st.sunday_surcharge_percent = body.sunday_surcharge_percent
    st.requires_material = body.requires_material
    st.requires_substance = body.requires_substance
    st.is_active = body.is_active
    st.sort_order = body.sort_order
    saved = await repo.save_service_type(st, DEFAULT_ORG)
    return _st_response(saved)


@router.delete(
    "/service-types/{service_type_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar tipo de servicio",
    dependencies=[Depends(PermissionChecker("servicios", "delete"))],
)
async def delete_service_type(service_type_id: UUID, session: DbSession) -> None:
    repo = SqlAlchemyCatalogRepository(session)
    await repo.delete_service_type(service_type_id)


# ============================================================
# ME (cliente autenticado — app móvil)
# ============================================================


@me_router.get(
    "/me/catalog",
    response_model=list[CategoryTree],
    summary="Catálogo para la app (solo activos)",
    description=(
        "Igual que `/catalog/tree` pero solo incluye categorías, servicios y "
        "tipos de servicio con `is_active=true` en cada nivel — nunca expone "
        "contenido desactivado al cliente en la app."
    ),
)
async def get_my_catalog(
    principal: CurrentPrincipal, session: DbSession
) -> list[CategoryTree]:
    if principal.role != "client":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ErrorCode.FORBIDDEN, "message": "Solo disponible para clientes"},
        )
    repo = SqlAlchemyCatalogRepository(session)
    categories = await repo.list_categories(DEFAULT_ORG)
    trees = [_cat_to_tree_active_only(cat) for cat in categories]
    return [tree for tree in trees if tree is not None]


# ============================================================
# HELPERS
# ============================================================


def _cat_to_tree_active_only(cat: ServiceCategory) -> CategoryTree | None:
    if not cat.is_active:
        return None
    services = []
    for s in cat.services:
        if not s.is_active:
            continue
        types = [_st_response(t) for t in s.service_types if t.is_active]
        services.append(
            ServiceWithTypes(
                id=s.id,
                category_id=s.category_id,
                name=s.name,
                is_active=s.is_active,
                sort_order=s.sort_order,
                service_types=types,
            )
        )
    return CategoryTree(
        id=cat.id,
        name=cat.name,
        is_active=cat.is_active,
        sort_order=cat.sort_order,
        services=services,
    )


def _st_response(st: ServiceType) -> ServiceTypeResponse:
    return ServiceTypeResponse(
        id=st.id,
        service_id=st.service_id,
        name=st.name,
        description=st.description,
        price=st.price,
        profession=st.profession.value,
        level=st.level.value,
        sunday_surcharge_percent=st.sunday_surcharge_percent,
        requires_material=st.requires_material,
        requires_substance=st.requires_substance,
        is_active=st.is_active,
    )


def _cat_to_tree(cat: ServiceCategory) -> CategoryTree:
    return CategoryTree(
        id=cat.id,
        name=cat.name,
        is_active=cat.is_active,
        sort_order=cat.sort_order,
        services=[
            ServiceWithTypes(
                id=s.id,
                category_id=s.category_id,
                name=s.name,
                is_active=s.is_active,
                sort_order=s.sort_order,
                service_types=[_st_response(t) for t in s.service_types],
            )
            for s in cat.services
        ],
    )
