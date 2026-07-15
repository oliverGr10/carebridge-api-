"""
Clients Module — Domain Ports.

Interfaces de repositorio que el dominio necesita.
La implementación concreta vive en infrastructure/.
"""

from abc import ABC, abstractmethod
from uuid import UUID

from app.modules.clients.domain.entities import Client, Patient


class ClientRepository(ABC):
    """Puerto: repositorio de clientes."""

    @abstractmethod
    async def get_by_id(self, client_id: UUID) -> Client | None: ...

    @abstractmethod
    async def get_by_email(self, email: str, organization_id: UUID) -> Client | None: ...

    @abstractmethod
    async def save(self, client: Client) -> Client: ...

    @abstractmethod
    async def delete(self, client_id: UUID) -> None: ...

    @abstractmethod
    async def list_all(
        self,
        organization_id: UUID,
        *,
        client_type: str | None = None,
        search: str | None = None,
        origin: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Client], int]: ...


class PatientRepository(ABC):
    """Puerto: repositorio de pacientes."""

    @abstractmethod
    async def get_by_id(self, patient_id: UUID) -> Patient | None: ...

    @abstractmethod
    async def list_by_client(self, client_id: UUID) -> list[Patient]: ...

    @abstractmethod
    async def save(self, patient: Patient) -> Patient: ...

    @abstractmethod
    async def delete(self, patient_id: UUID) -> None: ...
