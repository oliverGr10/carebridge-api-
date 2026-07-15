"""
Infrastructure — Database Session Management.

Configura el engine y la sesión asíncrona de SQLAlchemy.
Patrón: Session per Request — cada request HTTP obtiene su propia sesión
que se cierra al terminar (via Depends() de FastAPI).
"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    echo=settings.database_echo,
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
    pool_timeout=30,
    pool_recycle=300,  # Reciclar conexiones cada 5 min (evita stale connections)
    # Supabase usa pgBouncer en transaction mode: deshabilitar prepared statements
    connect_args={
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
        "command_timeout": 30,  # Timeout de 30s por query (evita runaway queries)
    },
)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency injection para FastAPI.

    Provee una sesión de DB por request y garantiza su cierre al terminar.
    Uso: `session: AsyncSession = Depends(get_db_session)`
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
