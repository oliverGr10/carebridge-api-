"""
Accounts Module — Domain Ports (interfaces de repositorio).

Define QUÉ necesita el dominio de accounts para funcionar.
La implementación concreta vive en accounts/infrastructure/.
"""

from abc import ABC, abstractmethod
from uuid import UUID

from app.modules.accounts.domain.entities import Admin


class AdminRepository(ABC):
    """Puerto: repositorio de administradores."""

    @abstractmethod
    async def get_by_id(self, admin_id: UUID) -> Admin | None:
        """Obtiene un admin por ID (excluye soft-deleted)."""
        ...

    @abstractmethod
    async def get_by_email(self, email: str, organization_id: UUID) -> Admin | None:
        """Obtiene un admin por email dentro de una organización."""
        ...

    @abstractmethod
    async def save(self, admin: Admin) -> Admin:
        """Persiste un admin (create o update)."""
        ...

    @abstractmethod
    async def list_all(self, organization_id: UUID) -> list[Admin]:
        """Lista todos los admins activos de una organización."""
        ...
