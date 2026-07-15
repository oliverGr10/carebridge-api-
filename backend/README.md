# ICN Backend — README

> API REST del sistema ICN — Servicios de Enfermería a Domicilio.  
> Arquitectura Hexagonal / Clean Architecture.  
> Stack: FastAPI + SQLAlchemy + PostgreSQL (Supabase).

---

## Requisitos

- Docker + Docker Compose
- (Opcional para desarrollo local sin Docker): Python 3.12+, pip

---

## Inicio Rápido (Docker)

```bash
# 1. Clonar el proyecto
cd ~/Desktop/Hospital

# 2. Configurar variables de entorno
cp backend/.env.example backend/.env
# Editar backend/.env con tus credenciales de Supabase

# 3. Levantar
make up

# 4. Verificar
make health
# → {"status": "ok", "version": "0.1.0", "db": "connected"}

# 5. Abrir documentación interactiva
open http://localhost:8080/docs
```

---

## Inicio Rápido (sin Docker)

```bash
cd backend

# Crear virtualenv
python3 -m venv .venv
source .venv/bin/activate

# Instalar dependencias
pip install -e ".[dev]"

# Configurar .env
cp .env.example .env
# Editar .env

# Ejecutar
uvicorn app.api.main:app --reload --port 8000
```

---

## Variables de Entorno (.env)

| Variable | Descripción | Ejemplo |
|----------|-------------|---------|
| `DATABASE_URL` | PostgreSQL connection string (asyncpg) | `postgresql+asyncpg://user:pass@host:6543/db` |
| `JWT_SECRET` | Secreto para firmar tokens JWT | `string-aleatorio-de-32-chars` |
| `JWT_ALGORITHM` | Algoritmo JWT | `HS256` |
| `ALLOWED_ORIGINS` | CORS origins permitidos (JSON array) | `["http://localhost:3000"]` |
| `RESEND_API_KEY` | API key de Resend para emails | (vacío = modo dev, imprime en logs) |
| `FRONTEND_URL` | URL del frontend (para links de reset) | `http://localhost:3000` |
| `ENVIRONMENT` | Entorno actual | `development` / `production` |
| `DEBUG` | Modo debug | `true` / `false` |

---

## Comandos (Makefile)

Ejecutar desde la raíz del proyecto (`~/Desktop/Hospital`):

| Comando | Acción |
|---------|--------|
| `make up` | Levantar backend en Docker |
| `make down` | Detener containers |
| `make build` | Rebuild imagen (sin cache) |
| `make logs` | Ver logs en tiempo real |
| `make restart` | Reiniciar (usa hot-reload) |
| `make lint` | Ruff check (sin corregir) |
| `make format` | Ruff fix + format |
| `make test` | Ejecutar tests |
| `make health` | Verificar que está vivo |
| `make login-test` | Probar login con admin demo |

---

## Estructura del Proyecto

```
backend/
├── app/
│   ├── api/                    # Capa de entrada (FastAPI)
│   │   ├── main.py             # App factory, middlewares, error handlers
│   │   ├── dependencies.py     # Auth, permisos, DB session
│   │   └── v1/router.py        # Monta routers de todos los módulos
│   ├── shared/domain/          # Kernel compartido (Python puro)
│   │   ├── entities.py         # Entity, AggregateRoot base
│   │   ├── value_objects.py    # Money, DocumentNumber, PhoneNumber
│   │   ├── exceptions.py       # DomainError, NotFound, Duplicate, etc.
│   │   └── ports.py            # Interfaces abstractas (Repository, UoW, etc.)
│   ├── modules/                # Módulos de negocio (Hexagonal por módulo)
│   │   ├── accounts/           # Auth + Admins + Permisos
│   │   ├── clients/            # Clientes + Pacientes
│   │   ├── staff/              # Personal + Jornadas + Banco + Tarifas
│   │   ├── catalog/            # Categorías → Servicios → Tipos
│   │   ├── inventory/          # Sustancias + Materiales + Stock
│   │   ├── holidays/           # Feriados unificados
│   │   ├── service_orders/     # Órdenes + Citas + State Machine
│   │   ├── reports/            # Reportes (JSON + Excel)
│   │   ├── notifications/      # Bandeja + Push simulado
│   │   └── site_content/       # CMS Web completo
│   ├── infrastructure/         # Infraestructura transversal
│   │   └── db/                 # SQLAlchemy engine, session, base models
│   └── config.py               # Settings (pydantic-settings)
├── Dockerfile                  # Multi-stage, non-root
├── pyproject.toml              # Dependencias + config de ruff/mypy/pytest
├── .env.example                # Template de variables
├── .dockerignore
├── API_ENDPOINTS.md            # Documentación de todos los endpoints
└── ESTADO_PROYECTO.md          # Estado actual + pendientes
```

---

## Credenciales de Demo

| Rol | Email | Password | Permisos |
|-----|-------|----------|----------|
| Super Admin | `admin@icn.pe` | `Demo1234!` | Todos (17 módulos) |
| Coordinadora | `coordinadora@icn.pe` | `Demo1234!` | Solo sección Apps |
| Contenido | `contenido@icn.pe` | `Demo1234!` | Solo sección Web |

---

## API Documentation

- **Swagger UI:** http://localhost:8080/docs
- **ReDoc:** http://localhost:8080/redoc
- **Markdown:** [API_ENDPOINTS.md](API_ENDPOINTS.md)

---

## Base de Datos

- **Proveedor:** Supabase (PostgreSQL 17)
- **Tablas:** 37
- **Datos de demo:** ~200 registros cubriendo todos los módulos
- **RLS:** Activado en todas las tablas (acceso solo vía backend, no vía Data API)

---

## Arquitectura

```
┌─────────────────────────────────────────────┐
│  API Layer (FastAPI routers, middlewares)     │
├─────────────────────────────────────────────┤
│  Application (Use Cases, orchestration)      │
├─────────────────────────────────────────────┤
│  Domain (Entities, Value Objects, Ports)     │  ← Python puro, sin dependencias
├─────────────────────────────────────────────┤
│  Infrastructure (SQLAlchemy, Email, Storage) │
└─────────────────────────────────────────────┘

Regla de dependencia: las capas internas NO importan de las externas.
```
