"""
Shared Domain — Value Objects.

Los Value Objects son inmutables, se comparan por valor (no por identidad),
y encapsulan validación de formato/reglas en su constructor.

Principio: "Make illegal states unrepresentable" — si un Value Object existe,
sus datos ya fueron validados.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


@dataclass(frozen=True)
class DocumentNumber:
    """Número de documento de identidad validado."""

    value: str
    document_type: str  # 'dni' | 'pasaporte' | 'ruc'

    def __post_init__(self) -> None:
        if self.document_type == "dni" and len(self.value) != 8:
            raise ValueError(f"DNI debe tener 8 dígitos, recibido: {len(self.value)}")
        if self.document_type == "ruc" and len(self.value) != 11:
            raise ValueError(f"RUC debe tener 11 dígitos, recibido: {len(self.value)}")
        if not self.value.strip():
            raise ValueError("Número de documento no puede estar vacío")

    @property
    def last4(self) -> str:
        """Últimos 4 caracteres para mostrar enmascarado."""
        return self.value[-4:]


@dataclass(frozen=True)
class Money:
    """Representa un monto monetario. Usa Decimal para evitar errores de punto flotante."""

    amount: Decimal
    currency: str = "PEN"  # Sol peruano por defecto

    def __post_init__(self) -> None:
        if self.amount < 0:
            raise ValueError(f"El monto no puede ser negativo: {self.amount}")

    def __add__(self, other: "Money") -> "Money":
        if self.currency != other.currency:
            raise ValueError(f"No se pueden sumar {self.currency} y {other.currency}")
        return Money(amount=self.amount + other.amount, currency=self.currency)

    def apply_surcharge(self, percentage: Decimal) -> "Money":
        """Aplica un recargo porcentual (ej. feriado, domingo)."""
        surcharge = self.amount * percentage / Decimal("100")
        return Money(amount=self.amount + surcharge, currency=self.currency)


@dataclass(frozen=True)
class PhoneNumber:
    """Número de teléfono peruano validado."""

    value: str

    def __post_init__(self) -> None:
        cleaned = self.value.replace(" ", "").replace("-", "")
        if not cleaned.replace("+", "").isdigit():
            raise ValueError(f"Teléfono inválido: {self.value}")
        if len(cleaned) < 7 or len(cleaned) > 15:
            raise ValueError(f"Teléfono debe tener entre 7 y 15 dígitos: {self.value}")


class Origin(StrEnum):
    """Canal de origen del registro."""

    APP = "app"
    WEB = "web"
    BACKOFFICE = "backoffice"
