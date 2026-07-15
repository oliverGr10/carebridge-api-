"""
ICN Backend — Shared Domain Layer.

Contiene las abstracciones base que usan TODOS los módulos:
- Entidades base (Entity, AggregateRoot)
- Value Objects genéricos (Money, DateRange, etc.)
- Excepciones de dominio
- Puertos (interfaces abstractas) transversales

REGLA HEXAGONAL: Este paquete es Python PURO.
No importa nada de FastAPI, SQLAlchemy ni infraestructura.
"""
