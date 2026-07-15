"""
Shared Domain — Puertos (Interfaces abstractas).

Los puertos definen QUÉ necesita el dominio del mundo exterior,
sin saber CÓMO se implementa. La implementación concreta vive en infrastructure/.

Patrón: Dependency Inversion Principle (SOLID - D).
El dominio define la interfaz → la infraestructura la implementa.
"""

from abc import ABC, abstractmethod
from typing import Any
from uuid import UUID


class Repository[T](ABC):
    """
    Puerto base para repositorios.

    Generic sobre T (la entidad de dominio). Cada módulo extiende
    esta interfaz con métodos específicos (ej. find_by_email en AccountsRepo).
    """

    @abstractmethod
    async def get_by_id(self, entity_id: UUID) -> T | None:
        """Obtiene una entidad por su ID. Retorna None si no existe o está eliminada."""
        ...

    @abstractmethod
    async def save(self, entity: T) -> T:
        """Persiste una entidad (create o update, según si tiene id)."""
        ...

    @abstractmethod
    async def delete(self, entity_id: UUID) -> None:
        """Soft delete: marca deleted_at, no elimina físicamente."""
        ...


class UnitOfWork(ABC):
    """
    Puerto para Unit of Work — coordina transacciones atómicas.

    Garantiza que múltiples operaciones de repositorio se ejecuten
    en una sola transacción de base de datos (commit o rollback completo).
    """

    @abstractmethod
    async def __aenter__(self) -> "UnitOfWork": ...

    @abstractmethod
    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None: ...

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def rollback(self) -> None: ...


class FileStorage(ABC):
    """Puerto para almacenamiento de archivos (imágenes, CVs)."""

    @abstractmethod
    async def upload(self, file_content: bytes, path: str, content_type: str) -> str:
        """Sube un archivo y retorna la URL pública."""
        ...

    @abstractmethod
    async def delete(self, path: str) -> None:
        """Elimina un archivo por su path."""
        ...


class NotificationSender(ABC):
    """Puerto para envío de notificaciones push (FCM/APNs)."""

    @abstractmethod
    async def send_push(
        self, device_tokens: list[str], title: str, body: str, data: dict[str, str] | None = None
    ) -> None:
        """Envía una notificación push a uno o más dispositivos."""
        ...


class AuditLogger(ABC):
    """Puerto para registro de auditoría."""

    @abstractmethod
    async def log(
        self,
        *,
        admin_id: UUID | None,
        action: str,
        entity_type: str,
        entity_id: UUID | None,
        old_values: dict[str, Any] | None = None,
        new_values: dict[str, Any] | None = None,
    ) -> None:
        """Registra una acción auditada."""
        ...
