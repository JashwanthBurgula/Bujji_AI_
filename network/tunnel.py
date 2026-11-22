"""
Bujji Network Tunnel Detection
Detects Tailscale IP for remote access from mobile devices.
"""
import socket
import subprocess
from loguru import logger

def get_tailscale_ip() -> str | None:
    """Detect Tailscale IP (100.x.x.x range) from network interfaces."""
    try:
        import psutil
        for iface, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET and addr.address.startswith('100.'):
                    return addr.address
    except Exception:
        pass
        
    try:
        # Fallback to ipconfig if psutil is not available
        import os
        if os.name == 'nt':
            output = subprocess.check_output(['ipconfig'], text=True)
            for line in output.split('\n'):
                if 'IPv4' in line and '100.' in line:
                    parts = line.split(':')
                    if len(parts) > 1:
                        ip = parts[1].strip()
                        if ip.startswith('100.'):
                            return ip
        else:
            output = subprocess.check_output(['ifconfig'], text=True)
            # basic parsing for unix ifconfig
            for line in output.split('\n'):
                if 'inet ' in line and '100.' in line:
                    parts = line.split()
                    for p in parts:
                        if p.startswith('100.'):
                            return p
    except Exception:
        pass
        
    return None

def get_lan_ip() -> str:
    """Get LAN IP address."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def get_network_info() -> dict:
    """Return all network info for clients."""
    return {
        'lan_ip': get_lan_ip(),
        'tailscale_ip': get_tailscale_ip(),
        'port': 8000,
        'mdns_name': 'bujji.local',
    }
