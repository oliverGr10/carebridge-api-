"""
Infrastructure — Database Base Model.

Define la clase declarativa base de SQLAlchemy para TODOS los modelos de persistencia.
Los modelos SQLAlchemy (infrastructure) están SEPARADOS de las entidades de dominio (domain).

Patrón: Data Mapper — el ORM mapea tablas a objetos, pero los objetos de dominio
no saben que existe una base de datos.
"""

from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """
    Clase declarativa base.

    Todos los modelos SQLAlchemy del proyecto heredan de aquí.
    NO es una entidad de dominio — es solo el mapeo a la tabla.
    """

    pass


class TimestampMixin:
    """Mixin para columnas de auditoría temporal (created_at, updated_at)."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SoftDeleteMixin:
    """Mixin para borrado lógico (soft delete)."""

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
