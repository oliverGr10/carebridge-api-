"""
Infrastructure — Adapter de almacenamiento: Supabase Storage.

Implementa el puerto `FileStorage` (app/shared/domain/ports.py) usando la
REST API de Supabase Storage directamente vía httpx (sin el SDK de supabase-py,
que no forma parte de las dependencias del proyecto).
"""

import httpx

from app.config import get_settings
from app.shared.domain.ports import FileStorage


class SupabaseStorage(FileStorage):
    def __init__(self, bucket: str | None = None) -> None:
        settings = get_settings()
        self._base_url = settings.supabase_url.rstrip("/")
        self._service_key = settings.supabase_service_key
        self._bucket = bucket or settings.supabase_storage_bucket

    async def upload(self, file_content: bytes, path: str, content_type: str) -> str:
        url = f"{self._base_url}/storage/v1/object/{self._bucket}/{path}"
        headers = {
            "Authorization": f"Bearer {self._service_key}",
            "apikey": self._service_key,
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, content=file_content)
            response.raise_for_status()
        return f"{self._base_url}/storage/v1/object/public/{self._bucket}/{path}"

    async def delete(self, path: str) -> None:
        url = f"{self._base_url}/storage/v1/object/{self._bucket}/{path}"
        headers = {
            "Authorization": f"Bearer {self._service_key}",
            "apikey": self._service_key,
        }
        async with httpx.AsyncClient() as client:
            response = await client.delete(url, headers=headers)
            response.raise_for_status()
