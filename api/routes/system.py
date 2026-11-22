import psutil
import socket
import time
from typing import Optional
from fastapi import APIRouter, Depends
from api.dependencies.auth import get_current_user
from database.models import User
import asyncio

try:
    from core import voice_input, voice_output
    VOICE_STATUS = True
except ImportError:
    VOICE_STATUS = False

# This is a stub for ollama_status check. In a real system you'd poll the ollama API
OLLAMA_STATUS = "unknown"

router = APIRouter()

START_TIME = time.time()

def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def get_tailscale_ip():
    try:
        interfaces = psutil.net_if_addrs()
        for iface_name, iface_addrs in interfaces.items():
            if "tailscale" in iface_name.lower():
                for addr in iface_addrs:
                    if addr.family == socket.AF_INET:
                        return addr.address
    except Exception:
        pass
    return None

@router.get("/status")
async def get_status():
    """NO AUTH REQUIRED - Public status endpoint"""
    return {
        "status": "online",
        "version": "2.0.0",
        "bujji_name": "Bujji"
    }

@router.get("/info")
async def get_info(current_user: User = Depends(get_current_user)):
    cpu_percent = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage('/')
    
    uptime_seconds = int(time.time() - START_TIME)
    
    return {
        "cpu_percent": cpu_percent,
        "ram_percent": memory.percent,
        "ram_used_gb": round(memory.used / (1024 ** 3), 2),
        "ram_total_gb": round(memory.total / (1024 ** 3), 2),
        "disk_percent": disk.percent,
        "ollama_status": OLLAMA_STATUS,
        "voice_status": VOICE_STATUS,
        "model_name": "llama3",  # Stub
        "uptime_seconds": uptime_seconds
    }

@router.get("/network")
async def get_network(current_user: User = Depends(get_current_user)):
    return {
        "lan_ip": get_lan_ip(),
        "tailscale_ip": get_tailscale_ip(),
        "port": 8000,
        "mdns_name": "bujji.local"
    }
