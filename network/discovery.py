"""
Bujji LAN Discovery
Advertises the Bujji server as 'bujji.local' using mDNS/Zeroconf.
Flutter and desktop apps scan for this to auto-discover the server.
"""
import socket
import threading
from loguru import logger
from config.settings import settings

try:
    from zeroconf import Zeroconf, ServiceInfo
    ZEROCONF_AVAILABLE = True
except ImportError:
    ZEROCONF_AVAILABLE = False

class BujjiDiscovery:
    def __init__(self):
        self.zeroconf = None
        self.service_info = None
        self.running = False
    
    def get_local_ip(self) -> str:
        """Get the machine's LAN IP address."""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            # Doesn't have to be reachable
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return "127.0.0.1"
    
    def start(self) -> bool:
        """Start advertising bujji.local on the network."""
        if not ZEROCONF_AVAILABLE:
            logger.warning("Zeroconf not available. LAN discovery disabled.")
            return False
            
        if self.running:
            return True
            
        try:
            ip = self.get_local_ip()
            self.zeroconf = Zeroconf()
            
            desc = {'version': '1.0', 'server': 'bujji'}
            self.service_info = ServiceInfo(
                "_http._tcp.local.",
                "Bujji Server._http._tcp.local.",
                addresses=[socket.inet_aton(ip)],
                port=8000,
                properties=desc,
                server="bujji.local."
            )
            
            self.zeroconf.register_service(self.service_info)
            self.running = True
            logger.info(f"mDNS Discovery started: bujji.local ({ip}:8000)")
            return True
        except Exception as e:
            logger.error(f"Failed to start mDNS discovery: {e}")
            return False
    
    def stop(self):
        if self.running and self.zeroconf:
            try:
                self.zeroconf.unregister_service(self.service_info)
                self.zeroconf.close()
                self.running = False
                logger.info("mDNS Discovery stopped")
            except Exception as e:
                logger.error(f"Error stopping mDNS discovery: {e}")

discovery = BujjiDiscovery()
