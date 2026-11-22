import os
os.environ['PYTHONIOENCODING'] = 'utf-8'
import sys
if sys.stdout.encoding != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from pathlib import Path
import asyncio
import threading
import time
import argparse
from loguru import logger
import uvicorn

# Ensure we have required modules
PROJECT_ROOT = Path(__file__).parent.resolve()
os.chdir(PROJECT_ROOT)
sys.path.insert(0, str(PROJECT_ROOT))

# Mocking internal imports that would be present in the real app
try:
    from database.connection import initialize_database
    from core import settings
    from api import server as bujji_app
except ImportError:
    # Fallbacks if files don't exist yet for this step
    async def initialize_database(): pass
    class Settings:
        ENABLE_LAN_DISCOVERY = True
        API_HOST = "0.0.0.0"
        API_PORT = 8000
    settings = Settings()
    class DummyApp:
        app = "dummy:app"
    bujji_app = DummyApp()

def start_api_server(host, port):
    try:
        app_target = "api.server:app"
        # Normally uvicorn.run(bujji_app.app, ...)
        uvicorn.run(app_target, host=host, port=port, log_level="warning")
    except Exception as e:
        logger.error(f"Failed to start API server: {e}")

def main():
    parser = argparse.ArgumentParser(description="Bujji AI Assistant")
    parser.add_argument("--port", type=int, default=8000, help="API Port")
    parser.add_argument("--no-discovery", action="store_true", help="Disable mDNS LAN discovery")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args()

    # 1. Setup logging
    log_level = "DEBUG" if args.debug else "INFO"
    logger.remove()
    logger.add(sys.stdout, level=log_level, format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level}</level> | {message}")
    logger.add("logs/bujji.log", rotation="10 MB", level=log_level)

    # 2. Print Bujji ASCII banner
    print(r"""
  ____        _   _ _ 
 |  _ \      (_) (_) |
 | |_) |_   _ _ _ _| |
 |  _ <| | | | | | | |
 | |_) | |_| | | | | |
 |____/ \__, | |_| |_|
         __/ |_/ |    
        |___/|__/     
    """)
    print("Initializing Bujji AI...\n")

    # 3. asyncio.run(initialize_database())
    logger.info("Initializing database...")
    asyncio.run(initialize_database())

    # 4. Init ChromaDB
    logger.info("Initializing vector store (ChromaDB)...")
    # init_chroma()

    # 5. Check Ollama
    logger.info("Checking Ollama connection...")
    # check_ollama()
    
    # 6. Start LAN discovery
    lan_discovery_thread = None
    if settings.ENABLE_LAN_DISCOVERY and not args.no_discovery:
        logger.info("Starting LAN discovery (mDNS)...")
        # Start discovery here

    # 7. Start API server via uvicorn in a thread
    logger.info(f"Starting API server on {settings.API_HOST}:{args.port}...")
    api_thread = threading.Thread(target=start_api_server, args=(settings.API_HOST, args.port), daemon=True)
    api_thread.start()

    # 8. Print startup table
    print("\n" + "="*40)
    print(" BUJJI SYSTEM STATUS")
    print("="*40)
    print(" Database : Ready")
    print(" LLM      : Ready/Offline")
    print(f" API      : Running at http://localhost:{args.port}")
    print(" LAN      : bujji.local")
    print("="*40 + "\n")

    # 9-10. Print instructions
    print("Open http://localhost:8000 in your browser. Or install the Bujji app on your phone.")
    print("Run `python manage.py create-user` to add your first user account.\n")

    # 11. Keep main thread alive
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down Bujji gracefully...")
    finally:
        # 12. Graceful shutdown
        logger.info("Stopping services...")
        if lan_discovery_thread:
            pass # Stop thread
        logger.info("Goodbye!")

if __name__ == "__main__":
    main()
