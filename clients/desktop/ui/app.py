import sys
from pathlib import Path
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon, QMenu
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtCore import QTimer
from clients.desktop.ui.main_window import MainWindow
from clients.desktop.ui.tray import BujjiTray
from clients.desktop.ui.api_client import api

class BujjiApp:
    def __init__(self):
        # Load stylesheet
        qss_path = Path(__file__).parent / "styles.qss"
        if qss_path.exists():
            QApplication.instance().setStyleSheet(qss_path.read_text())

        self.window = MainWindow(api)
        self.tray = BujjiTray(api, self.window)
        
        # Show login if not authenticated
        if not api.is_logged_in:
            self.window.show_login()
        else:
            self.window.show_chat()
        
        self.window.show()
        
        # Status check timer every 30s
        self.status_timer = QTimer()
        self.status_timer.timeout.connect(self._check_status)
        self.status_timer.start(30000)
        self._check_status()
    
    def _check_status(self):
        online = api.is_server_online()
        self.window.set_status(online)
        self.tray.set_status(online)
