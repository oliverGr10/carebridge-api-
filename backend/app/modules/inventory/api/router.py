"""
Inventory Module — API Router.

Endpoints:
  SUSTANCIAS:
  GET    /api/v1/inventory/substances          → Listar sustancias
  POST   /api/v1/inventory/substances          → Crear sustancia
  PATCH  /api/v1/inventory/substances/{id}     → Actualizar
  DELETE /api/v1/inventory/substances/{id}     → Soft delete

  MATERIALES:
  GET    /api/v1/inventory/materials            → Listar materiales
  POST   /api/v1/inventory/materials            → Crear material
  PATCH  /api/v1/inventory/materials/{id}       → Actualizar
  DELETE /api/v1/inventory/materials/{id}       → Soft delete

  MOVIMIENTOS DE STOCK:
  POST   /api/v1/inventory/movements            → Registrar movimiento
  GET    /api/v1/inventory/movements            → Listar movimientos
  GET    /api/v1/inventory/alerts               → Items con stock bajo
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, select, update

from app.api.dependencies import CurrentAdminId, CurrentPrincipal, DbSession, PermissionChecker
from app.modules.inventory.infrastructure.models import (
    InventoryMovementModel,
    MaterialModel,
    SubstanceModel,
)
from app.shared.domain.exceptions import EntityNotFoundError, ErrorCode, ValidationError

router = APIRouter(prefix="/inventory", tags=["Inventario (Sustancias & Materiales)"])

# Sin prefijo — ruta `/me/substances` literal, mismo patrón que
# `catalog/api/router.py::me_router`. Registrado aparte en v1/router.py.
me_router = APIRouter(tags=["Inventario (Sustancias & Materiales)"])

DEFAULT_ORG = UUID("00000000-0000-0000-0000-000000000001")


# ============================================================
# SCHEMAS
# ============================================================


class SubstanceRequest(BaseModel):
    name: str = Field(max_length=255)
    price_per_application: float = 0.0
    stock_quantity: int = 0
    stock_minimum_alert: int = 0
    is_active: bool = True


class UpdateSubstanceRequest(BaseModel):
    """Update parcial real: los campos omitidos no se tocan (a diferencia de SubstanceRequest)."""

    name: str | None = Field(default=None, max_length=255)
    price_per_application: float | None = None
    stock_quantity: int | None = None
    stock_minimum_alert: int | None = None
    is_active: bool | None = None


class SubstanceResponse(BaseModel):
    id: UUID
    name: str
    price_per_application: float
    stock_quantity: int
    stock_minimum_alert: int
    is_active: bool
    stock_status: str  # "ok" | "low" | "out"


class MaterialRequest(BaseModel):
    name: str = Field(max_length=255)
    variant: str | None = None
    stock_quantity: int = 0
    stock_minimum_alert: int = 0
    is_active: bool = True


class UpdateMaterialRequest(BaseModel):
    """Update parcial real: los campos omitidos no se tocan (a diferencia de MaterialRequest)."""

    name: str | None = Field(default=None, max_length=255)
    variant: str | None = None
    stock_quantity: int | None = None
    stock_minimum_alert: int | None = None
    is_active: bool | None = None


class MaterialResponse(BaseModel):
    id: UUID
    name: str
    variant: str | None = None
    stock_quantity: int
    stock_minimum_alert: int
    is_active: bool
    stock_status: str


class MovementRequest(BaseModel):
    material_id: UUID | None = None
    substance_id: UUID | None = None
    quantity: int = Field(description="Positivo=entrada, negativo=salida")
    movement_type: str = Field(description="entrada | salida | ajuste")
    reason: str | None = None


class MovementResponse(BaseModel):
    id: UUID
    material_id: UUID | None = None
    substance_id: UUID | None = None
    quantity: int
    movement_type: str
    reason: str | None = None
    appointment_id: UUID | None = None
    created_at: str


class StockAlert(BaseModel):
    item_type: str  # "material" | "substance"
    id: UUID
    name: str
    variant: str | None = None
    stock_quantity: int
    stock_minimum_alert: int


# ============================================================
# SUBSTANCES
# ============================================================


@router.get(
    "/substances",
    response_model=list[SubstanceResponse],
    summary="Listar sustancias",
    dependencies=[Depends(PermissionChecker("sustancias", "view"))],
)
async def list_substances(session: DbSession) -> list[SubstanceResponse]:
    stmt = (
        select(SubstanceModel)
        .where(
            and_(
                SubstanceModel.organization_id == DEFAULT_ORG,
                SubstanceModel.deleted_at.is_(None),
            )
        )
        .order_by(SubstanceModel.name)
    )
    result = await session.execute(stmt)
    return [_substance_response(m) for m in result.scalars().all()]


class MySubstanceResponse(BaseModel):
    id: UUID
    name: str


@me_router.get(
    "/me/substances",
    response_model=list[MySubstanceResponse],
    summary="Sustancias disponibles (cliente — solo id y nombre)",
    description=(
        "Para el picker de `POST /me/orders` cuando el tipo de servicio elegido "
        "tiene `requires_substance=true` — el cliente no tiene permiso de "
        "módulo `sustancias` (eso es admin-only, `GET /inventory/substances`), "
        "así que esta versión mínima solo expone `id`/`name` de las sustancias "
        "activas, sin precio ni stock (información interna de negocio)."
    ),
)
async def list_my_substances(
    principal: CurrentPrincipal, session: DbSession
) -> list[MySubstanceResponse]:
    if principal.role != "client":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": ErrorCode.FORBIDDEN, "message": "Solo disponible para clientes"},
        )
    stmt = (
        select(SubstanceModel.id, SubstanceModel.name)
        .where(
            and_(
                SubstanceModel.organization_id == DEFAULT_ORG,
                SubstanceModel.deleted_at.is_(None),
                SubstanceModel.is_active.is_(True),
            )
        )
        .order_by(SubstanceModel.name)
    )
    result = await session.execute(stmt)
    return [MySubstanceResponse(id=id_, name=name) for id_, name in result.all()]


@router.post(
    "/substances",
    response_model=SubstanceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear sustancia",
    dependencies=[Depends(PermissionChecker("sustancias", "create"))],
)
async def create_substance(body: SubstanceRequest, session: DbSession) -> SubstanceResponse:
    model = SubstanceModel(
        organization_id=DEFAULT_ORG,
        name=body.name,
        price_per_application=body.price_per_application,
        stock_quantity=body.stock_quantity,
        stock_minimum_alert=body.stock_minimum_alert,
        is_active=body.is_active,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return _substance_response(model)


@router.patch(
    "/substances/{substance_id}",
    response_model=SubstanceResponse,
    summary="Actualizar sustancia",
    dependencies=[Depends(PermissionChecker("sustancias", "edit"))],
)
async def update_substance(
    substance_id: UUID, body: UpdateSubstanceRequest, session: DbSession
) -> SubstanceResponse:
    model = await session.get(SubstanceModel, substance_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("Substance", str(substance_id))
    if body.name is not None:
        model.name = body.name
    if body.price_per_application is not None:
        model.price_per_application = body.price_per_application
    if body.stock_quantity is not None:
        model.stock_quantity = body.stock_quantity
    if body.stock_minimum_alert is not None:
        model.stock_minimum_alert = body.stock_minimum_alert
    if body.is_active is not None:
        model.is_active = body.is_active
    await session.flush()
    return _substance_response(model)


@router.delete(
    "/substances/{substance_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar sustancia",
    dependencies=[Depends(PermissionChecker("sustancias", "delete"))],
)
async def delete_substance(substance_id: UUID, session: DbSession) -> None:
    from datetime import UTC, datetime

    model = await session.get(SubstanceModel, substance_id)
    if model is None:
        raise EntityNotFoundError("Substance", str(substance_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# MATERIALS
# ============================================================


@router.get(
    "/materials",
    response_model=list[MaterialResponse],
    summary="Listar materiales",
    dependencies=[Depends(PermissionChecker("materiales", "view"))],
)
async def list_materials(session: DbSession) -> list[MaterialResponse]:
    stmt = (
        select(MaterialModel)
        .where(
            and_(
                MaterialModel.organization_id == DEFAULT_ORG,
                MaterialModel.deleted_at.is_(None),
            )
        )
        .order_by(MaterialModel.name, MaterialModel.variant)
    )
    result = await session.execute(stmt)
    return [_material_response(m) for m in result.scalars().all()]


@router.post(
    "/materials",
    response_model=MaterialResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear material",
    dependencies=[Depends(PermissionChecker("materiales", "create"))],
)
async def create_material(body: MaterialRequest, session: DbSession) -> MaterialResponse:
    model = MaterialModel(
        organization_id=DEFAULT_ORG,
        name=body.name,
        variant=body.variant,
        stock_quantity=body.stock_quantity,
        stock_minimum_alert=body.stock_minimum_alert,
        is_active=body.is_active,
    )
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return _material_response(model)


@router.patch(
    "/materials/{material_id}",
    response_model=MaterialResponse,
    summary="Actualizar material",
    dependencies=[Depends(PermissionChecker("materiales", "edit"))],
)
async def update_material(
    material_id: UUID, body: UpdateMaterialRequest, session: DbSession
) -> MaterialResponse:
    model = await session.get(MaterialModel, material_id)
    if model is None or model.deleted_at is not None:
        raise EntityNotFoundError("Material", str(material_id))
    if body.name is not None:
        model.name = body.name
    if body.variant is not None:
        model.variant = body.variant
    if body.stock_quantity is not None:
        model.stock_quantity = body.stock_quantity
    if body.stock_minimum_alert is not None:
        model.stock_minimum_alert = body.stock_minimum_alert
    if body.is_active is not None:
        model.is_active = body.is_active
    await session.flush()
    return _material_response(model)


@router.delete(
    "/materials/{material_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar material",
    dependencies=[Depends(PermissionChecker("materiales", "delete"))],
)
async def delete_material(material_id: UUID, session: DbSession) -> None:
    from datetime import UTC, datetime

    model = await session.get(MaterialModel, material_id)
    if model is None:
        raise EntityNotFoundError("Material", str(material_id))
    model.deleted_at = datetime.now(UTC)
    await session.flush()


# ============================================================
# INVENTORY MOVEMENTS
# ============================================================


@router.post(
    "/movements",
    response_model=MovementResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar movimiento de inventario",
    description=(
        "Registra entrada, salida o ajuste de stock.\n"
        "**Actualiza automáticamente** el stock_quantity del material/sustancia."
    ),
    dependencies=[Depends(PermissionChecker("materiales", "edit"))],
)
async def create_movement(
    body: MovementRequest, admin_id: CurrentAdminId, session: DbSession
) -> MovementResponse:
    if body.material_id is None and body.substance_id is None:
        raise ValidationError("Debe especificar material_id o substance_id")

    if body.material_id:
        await session.execute(
            update(MaterialModel)
            .where(MaterialModel.id == body.material_id)
            .values(stock_quantity=MaterialModel.stock_quantity + body.quantity)
        )
    if body.substance_id:
        await session.execute(
            update(SubstanceModel)
            .where(SubstanceModel.id == body.substance_id)
            .values(stock_quantity=SubstanceModel.stock_quantity + body.quantity)
        )

    movement = InventoryMovementModel(
        organization_id=DEFAULT_ORG,
        material_id=body.material_id,
        substance_id=body.substance_id,
        quantity=body.quantity,
        movement_type=body.movement_type,
        reason=body.reason,
        created_by=admin_id,
    )
    session.add(movement)
    await session.flush()
    await session.refresh(movement)
    return MovementResponse(
        id=movement.id,
        material_id=movement.material_id,
        substance_id=movement.substance_id,
        quantity=movement.quantity,
        movement_type=movement.movement_type,
        reason=movement.reason,
        appointment_id=movement.appointment_id,
        created_at=movement.created_at.isoformat(),
    )


@router.get(
    "/movements",
    response_model=list[MovementResponse],
    summary="Listar movimientos de inventario",
    dependencies=[Depends(PermissionChecker("materiales", "view"))],
)
async def list_movements(
    session: DbSession,
    material_id: UUID | None = Query(default=None),
    substance_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, le=200),
) -> list[MovementResponse]:
    filters = [InventoryMovementModel.organization_id == DEFAULT_ORG]
    if material_id:
        filters.append(InventoryMovementModel.material_id == material_id)
    if substance_id:
        filters.append(InventoryMovementModel.substance_id == substance_id)

    stmt = (
        select(InventoryMovementModel)
        .where(*filters)
        .order_by(InventoryMovementModel.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return [
        MovementResponse(
            id=m.id,
            material_id=m.material_id,
            substance_id=m.substance_id,
            quantity=m.quantity,
            movement_type=m.movement_type,
            reason=m.reason,
            appointment_id=m.appointment_id,
            created_at=m.created_at.isoformat(),
        )
        for m in result.scalars().all()
    ]


@router.get(
    "/alerts",
    response_model=list[StockAlert],
    summary="Items con stock bajo",
    description="Retorna materiales y sustancias cuyo stock está por debajo del mínimo.",
    dependencies=[Depends(PermissionChecker("materiales", "view"))],
)
async def stock_alerts(session: DbSession) -> list[StockAlert]:
    alerts: list[StockAlert] = []

    mat_stmt = select(MaterialModel).where(
        and_(
            MaterialModel.organization_id == DEFAULT_ORG,
            MaterialModel.deleted_at.is_(None),
            MaterialModel.stock_quantity <= MaterialModel.stock_minimum_alert,
            MaterialModel.stock_minimum_alert > 0,
        )
    )
    mat_result = await session.execute(mat_stmt)
    for m in mat_result.scalars().all():
        alerts.append(
            StockAlert(
                item_type="material",
                id=m.id,
                name=m.name,
                variant=m.variant,
                stock_quantity=m.stock_quantity,
                stock_minimum_alert=m.stock_minimum_alert,
            )
        )

    sub_stmt = select(SubstanceModel).where(
        and_(
            SubstanceModel.organization_id == DEFAULT_ORG,
            SubstanceModel.deleted_at.is_(None),
            SubstanceModel.stock_quantity <= SubstanceModel.stock_minimum_alert,
            SubstanceModel.stock_minimum_alert > 0,
        )
    )
    sub_result = await session.execute(sub_stmt)
    for s in sub_result.scalars().all():
        alerts.append(
            StockAlert(
                item_type="substance",
                id=s.id,
                name=s.name,
                variant=None,
                stock_quantity=s.stock_quantity,
                stock_minimum_alert=s.stock_minimum_alert,
            )
        )

    return alerts


# ============================================================
# HELPERS
# ============================================================


def _stock_status(qty: int, alert: int) -> str:
    if qty <= 0:
        return "out"
    if alert > 0 and qty <= alert:
        return "low"
    return "ok"


def _substance_response(m: SubstanceModel) -> SubstanceResponse:
    return SubstanceResponse(
        id=m.id,
        name=m.name,
        price_per_application=float(m.price_per_application),
        stock_quantity=m.stock_quantity,
        stock_minimum_alert=m.stock_minimum_alert,
        is_active=m.is_active,
        stock_status=_stock_status(m.stock_quantity, m.stock_minimum_alert),
    )


def _material_response(m: MaterialModel) -> MaterialResponse:
    return MaterialResponse(
        id=m.id,
        name=m.name,
        variant=m.variant,
        stock_quantity=m.stock_quantity,
        stock_minimum_alert=m.stock_minimum_alert,
        is_active=m.is_active,
        stock_status=_stock_status(m.stock_quantity, m.stock_minimum_alert),
    )
