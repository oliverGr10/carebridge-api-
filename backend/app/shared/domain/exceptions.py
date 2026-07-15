"""
Shared Domain — Excepciones de dominio.

Jerarquía de excepciones que representan errores de NEGOCIO (no técnicos).
Cada excepción tiene un código legible por máquina y un mensaje para humanos.

Principio: las capas externas (API, infraestructura) capturan estas excepciones
y las traducen al formato de respuesta apropiado (HTTP status codes, mensajes JSON).
"""

from enum import StrEnum


class ErrorCode(StrEnum):
    """Los 9 códigos de error documentados en `backend/API_ENDPOINTS.md` →
    "Errores — Formato estándar". Única fuente de verdad — antes cada
    excepción hardcodeaba su propio string literal (`code="VALIDATION_ERROR"`,
    etc.), repetido también en `app/api/dependencies.py` y `app/api/main.py`
    (MISSING_TOKEN/INVALID_TOKEN/RATE_LIMIT_EXCEEDED, que no pasan por una
    `DomainError`). Un typo en cualquiera de esos sitios rompía en silencio
    el `error.code === '...'` del lado del cliente (icn-app, Hospital-frontend)."""

    MISSING_TOKEN = "MISSING_TOKEN"
    INVALID_TOKEN = "INVALID_TOKEN"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    DUPLICATE = "DUPLICATE"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class DomainError(Exception):
    """Excepción base de dominio. Todas las excepciones de negocio heredan de aquí."""

    def __init__(self, message: str, code: ErrorCode | str = "DOMAIN_ERROR") -> None:
        self.message = message
        self.code = code
        super().__init__(message)


class EntityNotFoundError(DomainError):
    """La entidad solicitada no existe o fue eliminada (soft delete)."""

    def __init__(self, entity_type: str, entity_id: str) -> None:
        super().__init__(
            message=f"{entity_type} con id '{entity_id}' no encontrado",
            code=ErrorCode.NOT_FOUND,
        )


class DuplicateEntityError(DomainError):
    """Ya existe una entidad con el mismo valor único (email, documento, etc.)."""

    def __init__(self, entity_type: str, field: str, value: str) -> None:
        super().__init__(
            message=f"Ya existe un {entity_type} con {field} = '{value}'",
            code=ErrorCode.DUPLICATE,
        )


class InvalidTransitionError(DomainError):
    """Transición de estado no permitida (máquina de estados de Orden)."""

    def __init__(self, current_status: str, target_status: str) -> None:
        super().__init__(
            message=f"No se puede cambiar de '{current_status}' a '{target_status}'",
            code=ErrorCode.INVALID_TRANSITION,
        )


class AuthenticationError(DomainError):
    """Credenciales inválidas o cuenta bloqueada."""

    def __init__(self, message: str = "Credenciales inválidas") -> None:
        super().__init__(message=message, code=ErrorCode.AUTHENTICATION_FAILED)


class AuthorizationError(DomainError):
    """El usuario no tiene permisos para esta acción."""

    def __init__(self, action: str, resource: str) -> None:
        super().__init__(
            message=f"No tiene permiso para '{action}' en '{resource}'",
            code=ErrorCode.FORBIDDEN,
        )


class ValidationError(DomainError):
    """Error de validación de datos de dominio."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, code=ErrorCode.VALIDATION_ERROR)
