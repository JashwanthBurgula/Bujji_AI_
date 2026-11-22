import asyncio
import asyncpg
from loguru import logger
import chromadb
from config.settings import settings
from database.session import create_tables, AsyncSessionLocal

async def get_db_session():
    return AsyncSessionLocal()

async def initialize_database() -> None:
    logger.info("Initializing PostgreSQL database...")
    
    # Extract DB name from URL (assumes postgresql+asyncpg://user:pass@host:port/dbname)
    db_name = settings.DATABASE_URL.split('/')[-1]
    base_url = (
    settings.DATABASE_URL
    .replace("postgresql+asyncpg://", "postgresql://")
    .rsplit("/", 1)[0]
)
    
    try:
        # Connect to default postgres db to create bujji_ai if it doesn't exist
        conn = await asyncpg.connect(f"{base_url}/postgres")
        db_exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", db_name
        )
        if not db_exists:
            logger.info(f"Database {db_name} does not exist. Creating...")
            await conn.execute(f'CREATE DATABASE "{db_name}"')
            logger.info(f"Database {db_name} created.")
        else:
            logger.info(f"Database {db_name} already exists.")
        await conn.close()
    except Exception as e:
        logger.error(f"Error checking/creating database: {e}")
        # Proceed anyway as it might just be a permissions issue with connecting to 'postgres' DB

    # Create tables
    await create_tables()
    
    # Initialize ChromaDB
    logger.info("Initializing ChromaDB collections...")
    chroma_path = settings.full_chroma_path
    chroma_path.mkdir(parents=True, exist_ok=True)
    
    client = chromadb.PersistentClient(path=str(chroma_path))
    client.get_or_create_collection(name="memories")
    client.get_or_create_collection(name="documents")
    client.get_or_create_collection(name="conversations")
    logger.info("ChromaDB collections initialized successfully.")

def init_db_sync() -> None:
    asyncio.run(initialize_database())

if __name__ == "__main__":
    init_db_sync()
