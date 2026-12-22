from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from database.models import Base
from config.settings import settings
from loguru import logger

if settings.DATABASE_URL:
    engine = create_async_engine(settings.DATABASE_URL, echo=settings.DEBUG)
    AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)
else:
    engine = None
    AsyncSessionLocal = None

async def get_db() -> AsyncSession:
    if AsyncSessionLocal is None:
        raise RuntimeError("DATABASE_URL is not configured. Legacy PostgreSQL server is retired.")
    async with AsyncSessionLocal() as session:
        yield session

async def create_tables():
    if engine is None:
        raise RuntimeError("DATABASE_URL is not configured. Legacy PostgreSQL server is retired.")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        logger.info('All PostgreSQL tables created/verified.')
