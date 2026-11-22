from PyQt6.QtWidgets import QSystemTrayIcon, QMenu, QApplication
from PyQt6.QtGui import QIcon, QPixmap, QColor, QPainter
from PyQt6.QtCore import Qt

class BujjiTray(QSystemTrayIcon):
    def __init__(self, api, main_window):
        super().__init__()
        self.api = api
        self.main_window = main_window
        
        # Create a colored circle icon programmatically (no image file needed)
        icon = self._create_icon(online=False)
        self.setIcon(icon)
        
        # Context menu
        menu = QMenu()
        self.open_action = menu.addAction('Open Bujji')
        self.status_action = menu.addAction('Status: Checking...')
        self.status_action.setEnabled(False)
        menu.addSeparator()
        quit_action = menu.addAction('Quit')
        
        self.open_action.triggered.connect(self._open_window)
        quit_action.triggered.connect(QApplication.quit)
        
        self.setContextMenu(menu)
        self.activated.connect(self._on_activate)
        self.show()
    
    def _create_icon(self, online: bool) -> QIcon:
        """Draw a colored circle: green=online, red=offline."""
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        color = QColor('#10b981') if online else QColor('#ef4444')
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        
        painter.drawEllipse(12, 12, 40, 40)
        painter.end()
        
        return QIcon(pixmap)
    
    def set_status(self, online: bool):
        self.setIcon(self._create_icon(online))
        self.status_action.setText(f'Status: {"Online" if online else "Offline"}')
        self.setToolTip(f'Bujji AI — {"Online" if online else "Offline"}')
    
    def _open_window(self):
        self.main_window.show()
        self.main_window.raise_()
        self.main_window.activateWindow()
    
    def _on_activate(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._open_window()
