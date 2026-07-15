"""
Catalog Module — Infrastructure: SQLAlchemy Models.
"""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.db.base import Base, SoftDeleteMixin, TimestampMixin

_profession = SAEnum("enfermera", "tecnico", name="profession", create_type=False)
_level = SAEnum("nivel_1", "nivel_2", "nivel_3", name="service_level", create_type=False)


class ServiceCategoryModel(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "service_categories"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    services: Mapped[list["ServiceModel"]] = relationship(
        back_populates="category", lazy="selectin"
    )


class ServiceModel(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "services"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    category_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("service_categories.id"), nullable=False
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    category: Mapped["ServiceCategoryModel"] = relationship(back_populates="services")
    service_types: Mapped[list["ServiceTypeModel"]] = relationship(
        back_populates="service", lazy="selectin"
    )


class ServiceTypeModel(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "service_types"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    service_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("services.id"), nullable=False
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    profession: Mapped[str] = mapped_column(_profession, nullable=False)
    level: Mapped[str] = mapped_column(_level, nullable=False)
    sunday_surcharge_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, server_default="0"
    )
    requires_material: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_substance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    service: Mapped["ServiceModel"] = relationship(back_populates="service_types")
