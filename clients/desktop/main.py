import sys
import os
from pathlib import Path

# Add project root to path for config access
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon
from PyQt6.QtCore import Qt
from clients.desktop.ui.app import BujjiApp

if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setApplicationName('Bujji')
    app.setApplicationVersion('2.0.0')
    app.setOrganizationName('Jashwanth')
    
    # High DPI support
    app.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps)
    
    bujji = BujjiApp()
    sys.exit(app.exec())
