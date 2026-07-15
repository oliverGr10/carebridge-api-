"""
Mobile Auth Module — Helpers de lockout genéricos.

Replica `Admin.record_failed_attempt` / `record_successful_login`
(app/modules/accounts/domain/entities.py) pero operando directamente sobre
instancias de StaffModel/ClientModel, que no tienen una entidad de dominio
rica para este módulo (evita duplicar 3 veces la misma lógica de bloqueo).
"""

from datetime import UTC, datetime, timedelta
from typing import Protocol


class LockableModel(Protocol):
    failed_login_attempts: int
    locked_until: datetime | None
    last_login_at: datetime | None


def is_locked(model: LockableModel) -> bool:
    return model.locked_until is not None and model.locked_until > datetime.now(UTC)


def record_failed_attempt(model: LockableModel, *, max_attempts: int, lockout_minutes: int) -> None:
    model.failed_login_attempts += 1
    if model.failed_login_attempts >= max_attempts:
        model.locked_until = datetime.now(UTC) + timedelta(minutes=lockout_minutes)


def record_successful_login(model: LockableModel) -> None:
    model.failed_login_attempts = 0
    model.locked_until = None
    model.last_login_at = datetime.now(UTC)
