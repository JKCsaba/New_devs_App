from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from ..config import settings


class DatabasePool:
    def __init__(self):
        self.engine = None
        self.session_factory = None

    async def initialize(self):
        if self.session_factory is not None:
            return
        # Use DATABASE_URL and SQLAlchemy's async-compatible pool.
        url = make_url(settings.database_url).set(drivername="postgresql+asyncpg")
        self.engine = create_async_engine(
            url, pool_size=20, max_overflow=30, pool_pre_ping=True,
            pool_recycle=3600, connect_args={"timeout": 5},
        )
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def close(self):
        if self.engine is not None:
            await self.engine.dispose()
        self.engine = None
        self.session_factory = None

    def get_session(self) -> AsyncSession:
        if self.session_factory is None:
            raise RuntimeError("Database pool not initialized")
        return self.session_factory()


db_pool = DatabasePool()


async def get_db_session():
    await db_pool.initialize()
    async with db_pool.get_session() as session:
        yield session
