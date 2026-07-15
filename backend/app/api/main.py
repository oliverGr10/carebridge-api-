"""
ICN Backend — Punto de entrada de la aplicación FastAPI.

Responsabilidades:
- Crear la instancia de FastAPI
- Configurar middlewares (CORS, rate limiting, error handlers)
- Montar routers de API
- Montar SQLAdmin (panel de administración puente)
- Health check endpoint
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import IntegrityError

from app.api.v1.router import router as v1_router
from app.config import get_settings
from app.shared.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    DomainError,
    DuplicateEntityError,
    EntityNotFoundError,
    ErrorCode,
    ValidationError,
)
from app.shared.rate_limit import limiter

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup/shutdown events."""
    from app.infrastructure.db.session import engine

    async with engine.begin() as conn:
        await conn.execute(__import__("sqlalchemy").text("SELECT 1"))

    # Recordatorios de citas (recordatorio_cliente/recordatorio_personal) —
    # único job periódico del backend, corre en background durante toda la
    # vida del proceso (ver app/infrastructure/scheduling/reminders.py).
    from app.infrastructure.scheduling.reminders import run_reminder_loop

    reminder_task = asyncio.create_task(run_reminder_loop())

    yield

    reminder_task.cancel()
    await engine.dispose()


def create_app() -> FastAPI:
    """
    Factory de la aplicación.

    Patrón: Application Factory — permite crear múltiples instancias
    (útil para tests con configuración distinta).
    """
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "API REST del sistema ICN — Servicios de Enfermería a Domicilio.\n\n"
            "Arquitectura: Hexagonal / Clean Architecture\n"
            "Stack: FastAPI + SQLAlchemy + PostgreSQL (Supabase)"
        ),
        docs_url="/docs" if not settings.is_production else None,
        redoc_url="/redoc" if not settings.is_production else None,
        lifespan=lifespan,
    )

    # --- Middlewares ---
    # NOTA: en FastAPI/Starlette los middlewares se ejecutan en ORDEN INVERSO.
    # CORS se agrega PRIMERO para que sea el MÁS EXTERNO (ejecuta último en el stack,
    # garantizando que SIEMPRE añade headers CORS incluso en respuestas de error 500).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],  # Para descargas Excel
    )

    # --- Rate Limiting ---
    app.state.limiter = limiter

    @app.exception_handler(RateLimitExceeded)
    async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={
                "code": ErrorCode.RATE_LIMIT_EXCEEDED,
                "message": "Demasiadas solicitudes. Intente de nuevo más tarde.",
            },
        )

    # --- Domain Exception Handlers ---
    @app.exception_handler(RequestValidationError)
    async def pydantic_validation_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Convierte errores de validación de Pydantic a nuestro formato estándar."""
        errors = exc.errors()
        messages = []
        for err in errors:
            field = " → ".join(str(loc) for loc in err["loc"] if loc != "body")
            messages.append(f"{field}: {err['msg']}")
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "code": ErrorCode.VALIDATION_ERROR,
                "message": "; ".join(messages),
                "details": [
                    {
                        "field": ".".join(str(loc) for loc in e["loc"] if loc != "body"),
                        "error": e["msg"],
                    }
                    for e in errors
                ],
            },
        )

    @app.exception_handler(EntityNotFoundError)
    async def not_found_handler(request: Request, exc: EntityNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(AuthenticationError)
    async def auth_error_handler(request: Request, exc: AuthenticationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(AuthorizationError)
    async def authz_error_handler(request: Request, exc: AuthorizationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(DuplicateEntityError)
    async def duplicate_handler(request: Request, exc: DuplicateEntityError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(ValidationError)
    async def validation_handler(request: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"code": exc.code, "message": exc.message},
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
        """
        Constraint UNIQUE de la BD violada (p.ej. email/documento reutilizado de un
        registro con soft delete, que los checks de duplicado en la capa de aplicación
        no detectan porque filtran deleted_at IS NULL). Sin este handler, cae en el
        catch-all de Exception y responde 500 en vez de 409.
        """
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "code": ErrorCode.DUPLICATE,
                "message": "Ya existe un registro con ese valor único (email o documento).",
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        import logging

        logging.getLogger("uvicorn.error").exception("Unhandled exception", exc_info=exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"code": ErrorCode.INTERNAL_ERROR, "message": "Error interno del servidor"},
        )

    # --- Routers ---
    app.include_router(v1_router)

    # --- Security Headers Middleware ---
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        # Hide server identity
        response.headers["Server"] = "ICN"
        return response

    # --- Request Logging Middleware ---
    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        import logging
        import time

        start = time.perf_counter()
        response = await call_next(request)
        duration = (time.perf_counter() - start) * 1000
        if request.url.path != "/health":
            logging.getLogger("icn.access").info(
                f"{request.method} {request.url.path} → {response.status_code} ({duration:.0f}ms)"
            )
        return response

    # --- Health Check (deep) ---
    @app.get("/health", tags=["System"])
    async def health_check() -> dict[str, str]:
        """
        Health check — verifica servicio + conexión a DB.

        Usado por Render, UptimeRobot, Docker.
        """
        from app.infrastructure.db.session import engine

        try:
            async with engine.begin() as conn:
                await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
            db_status = "connected"
        except Exception:
            db_status = "disconnected"
        return {"status": "ok", "version": settings.app_version, "db": db_status}

    return app


app = create_app()
