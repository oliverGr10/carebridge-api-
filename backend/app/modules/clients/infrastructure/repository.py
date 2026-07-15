"""
Clients Module — Infrastructure: Repository Implementation.

Data Mapper: convierte entre ClientModel/PatientModel (tabla) ↔ Client/Patient (dominio).
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.clients.domain.entities import (
    Client,
    ClientType,
    DocumentType,
    Gender,
    Patient,
)
from app.modules.clients.domain.ports import ClientRepository, PatientRepository
from app.modules.clients.infrastructure.models import ClientModel, PatientModel


class SqlAlchemyClientRepository(ClientRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, client_id: UUID) -> Client | None:
        stmt = select(ClientModel).where(
            and_(ClientModel.id == client_id, ClientModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def get_by_email(self, email: str, organization_id: UUID) -> Client | None:
        stmt = select(ClientModel).where(
            and_(
                ClientModel.email == email,
                ClientModel.organization_id == organization_id,
                ClientModel.deleted_at.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def save(self, client: Client, *, is_new: bool = False) -> Client:
        """
        Persiste un cliente.

        Args:
            client: Entidad de dominio
            is_new: True = INSERT, False = UPDATE (por ID)
        """
        if is_new:
            model = self._to_model(client)
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)
            return self._to_domain(model)
        else:
            # UPDATE: use bulk update to avoid MissingGreenlet
            from sqlalchemy import update

            stmt = (
                update(ClientModel)
                .where(ClientModel.id == client.id)
                .values(
                    email=client.email,
                    phone=client.phone,
                    landline=client.landline,
                    address=client.address,
                    address_reference=client.address_reference,
                    latitude=client.latitude,
                    longitude=client.longitude,
                    is_active=client.is_active,
                    consent_given=client.consent_given,
                    consent_given_at=client.consent_given_at,
                    first_name=client.first_name,
                    last_name=client.last_name,
                    document_type=(client.document_type.value if client.document_type else None),
                    document_number=client.document_number,
                    gender=client.gender.value if client.gender else None,
                    birth_date=client.birth_date,
                    ruc=client.ruc,
                    business_name=client.business_name,
                    legal_rep_first_name=client.legal_rep_first_name,
                    legal_rep_last_name=client.legal_rep_last_name,
                    manager_first_name=client.manager_first_name,
                    manager_last_name=client.manager_last_name,
                )
            )
            await self._session.execute(stmt)
            await self._session.flush()
            # Re-fetch clean (new select, no stale cache)
            return await self.get_by_id(client.id)  # type: ignore

    async def delete(self, client_id: UUID) -> None:
        stmt = select(ClientModel).where(ClientModel.id == client_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    async def update_photo(self, client_id: UUID, photo_url: str | None) -> None:
        """Update aislado de `photo_url` — no pasa por `save()` a propósito,
        para que la subida de foto (`POST /me/profile/photo`) sea independiente
        del resto de campos del perfil."""
        stmt = update(ClientModel).where(ClientModel.id == client_id).values(photo_url=photo_url)
        await self._session.execute(stmt)
        await self._session.flush()

    async def list_all(
        self,
        organization_id: UUID,
        *,
        client_type: str | None = None,
        search: str | None = None,
        origin: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Client], int]:
        base_filter = and_(
            ClientModel.organization_id == organization_id,
            ClientModel.deleted_at.is_(None),
        )

        filters = [base_filter]
        if client_type:
            filters.append(ClientModel.client_type == client_type)
        if origin:
            filters.append(ClientModel.origin == origin)
        if search:
            like = f"%{search}%"
            filters.append(
                or_(
                    ClientModel.first_name.ilike(like),
                    ClientModel.last_name.ilike(like),
                    ClientModel.business_name.ilike(like),
                    ClientModel.email.ilike(like),
                    ClientModel.document_number.ilike(like),
                    ClientModel.phone.ilike(like),
                )
            )

        count_stmt = select(func.count()).select_from(ClientModel).where(*filters)
        total = (await self._session.execute(count_stmt)).scalar() or 0

        stmt = (
            select(ClientModel)
            .where(*filters)
            .order_by(ClientModel.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        models = result.scalars().all()
        return [self._to_domain(m) for m in models], total

    def _to_domain(self, model: ClientModel) -> Client:
        return Client(
            id=model.id,
            organization_id=model.organization_id,
            client_type=ClientType(model.client_type),
            email=model.email,
            password_hash=model.password_hash,
            phone=model.phone,
            landline=model.landline,
            address=model.address,
            address_reference=model.address_reference,
            latitude=float(model.latitude),
            longitude=float(model.longitude),
            origin=model.origin,
            is_active=model.is_active,
            consent_given=model.consent_given,
            consent_given_at=model.consent_given_at,
            document_type=DocumentType(model.document_type) if model.document_type else None,
            document_number=model.document_number,
            first_name=model.first_name,
            last_name=model.last_name,
            gender=Gender(model.gender) if model.gender else None,
            birth_date=model.birth_date,
            ruc=model.ruc,
            business_name=model.business_name,
            legal_rep_first_name=model.legal_rep_first_name,
            legal_rep_last_name=model.legal_rep_last_name,
            manager_first_name=model.manager_first_name,
            manager_last_name=model.manager_last_name,
            photo_url=model.photo_url,
            created_by=model.created_by,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    def _to_model(self, client: Client) -> ClientModel:
        return ClientModel(
            organization_id=client.organization_id,
            client_type=client.client_type.value,
            email=client.email,
            password_hash=client.password_hash,
            phone=client.phone,
            landline=client.landline,
            address=client.address,
            address_reference=client.address_reference,
            latitude=client.latitude,
            longitude=client.longitude,
            origin=client.origin,
            is_active=client.is_active,
            consent_given=client.consent_given,
            consent_given_at=client.consent_given_at,
            document_type=client.document_type.value if client.document_type else None,
            document_number=client.document_number,
            first_name=client.first_name,
            last_name=client.last_name,
            gender=client.gender.value if client.gender else None,
            birth_date=client.birth_date,
            ruc=client.ruc,
            business_name=client.business_name,
            legal_rep_first_name=client.legal_rep_first_name,
            legal_rep_last_name=client.legal_rep_last_name,
            manager_first_name=client.manager_first_name,
            manager_last_name=client.manager_last_name,
            created_by=client.created_by,
        )


class SqlAlchemyPatientRepository(PatientRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, patient_id: UUID) -> Patient | None:
        stmt = select(PatientModel).where(
            and_(PatientModel.id == patient_id, PatientModel.deleted_at.is_(None))
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def list_by_client(self, client_id: UUID) -> list[Patient]:
        stmt = (
            select(PatientModel)
            .where(
                and_(
                    PatientModel.client_id == client_id,
                    PatientModel.deleted_at.is_(None),
                )
            )
            .order_by(PatientModel.first_name)
        )
        result = await self._session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]

    async def save(self, patient: Patient) -> Patient:
        if patient.id:
            existing = await self._session.get(PatientModel, patient.id)
        else:
            existing = None

        if existing is None:
            model = self._to_model(patient)
            self._session.add(model)
            await self._session.flush()
            await self._session.refresh(model)
            return self._to_domain(model)
        else:
            existing.first_name = patient.first_name
            existing.last_name = patient.last_name
            existing.document_type = patient.document_type
            existing.document_number = patient.document_number
            existing.phone = patient.phone
            existing.email = patient.email
            existing.gender = patient.gender
            existing.birth_date = patient.birth_date
            existing.address = patient.address
            existing.address_reference = patient.address_reference
            existing.latitude = patient.latitude
            existing.longitude = patient.longitude
            existing.notes = patient.notes
            existing.is_active = patient.is_active
            await self._session.flush()
            return self._to_domain(existing)

    async def delete(self, patient_id: UUID) -> None:
        stmt = select(PatientModel).where(PatientModel.id == patient_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model:
            model.deleted_at = datetime.now(UTC)
            await self._session.flush()

    def _to_domain(self, model: PatientModel) -> Patient:
        return Patient(
            id=model.id,
            client_id=model.client_id,
            organization_id=model.organization_id,
            first_name=model.first_name,
            last_name=model.last_name,
            document_type=DocumentType(model.document_type) if model.document_type else None,
            document_number=model.document_number,
            phone=model.phone,
            email=model.email,
            gender=Gender(model.gender) if model.gender else None,
            birth_date=model.birth_date,
            address=model.address,
            address_reference=model.address_reference,
            latitude=float(model.latitude) if model.latitude else None,
            longitude=float(model.longitude) if model.longitude else None,
            notes=model.notes,
            is_active=model.is_active,
        )

    def _to_model(self, patient: Patient) -> PatientModel:
        return PatientModel(
            client_id=patient.client_id,
            organization_id=patient.organization_id,
            first_name=patient.first_name,
            last_name=patient.last_name,
            document_type=patient.document_type.value if patient.document_type else None,
            document_number=patient.document_number,
            phone=patient.phone,
            email=patient.email,
            gender=patient.gender.value if patient.gender else None,
            birth_date=patient.birth_date,
            address=patient.address,
            address_reference=patient.address_reference,
            latitude=patient.latitude,
            longitude=patient.longitude,
            notes=patient.notes,
            is_active=patient.is_active,
        )
