from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QLineEdit, QPushButton, QLabel, QFrame, QScrollArea, QStackedWidget,
    QApplication, QSizePolicy, QSpacerItem)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QPoint
from PyQt6.QtGui import QFont, QColor, QPalette, QIcon, QMouseEvent
from clients.desktop.ui.chat_worker import ChatWorker
from clients.desktop.ui.api_client import BujjiApiClient

class MessageBubble(QFrame):
    def __init__(self, role: str, content: str):
        super().__init__()
        self.role = role
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 10, 15, 10)
        
        self.label = QLabel(content)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        
        if role == 'user':
            self.setStyleSheet("""
                QFrame {
                    background-color: #7c3aed;
                    border-radius: 12px;
                    border-top-right-radius: 2px;
                }
                QLabel { color: white; }
            """)
        else:
            self.setStyleSheet("""
                QFrame {
                    background-color: rgba(255, 255, 255, 0.05);
                    border: 1px solid rgba(255, 255, 255, 0.1);
                    border-radius: 12px;
                    border-top-left-radius: 2px;
                }
                QLabel { color: #f1f5f9; }
            """)
            
        layout.addWidget(self.label)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)

class MainWindow(QMainWindow):
    def __init__(self, api: BujjiApiClient):
        super().__init__()
        self.api = api
        self.chat_worker = None
        
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(900, 700)
        self._drag_pos = None
        
        self.central_widget = QWidget()
        self.central_widget.setObjectName("mainWidget")
        self.central_widget.setStyleSheet("""
            #mainWidget {
                background-color: #0a0a0f;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 15px;
            }
        """)
        self.setCentralWidget(self.central_widget)
        
        main_layout = QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        
        # Title bar
        self.title_bar = QFrame()
        self.title_bar.setFixedHeight(40)
        title_layout = QHBoxLayout(self.title_bar)
        title_layout.setContentsMargins(15, 0, 10, 0)
        
        self.title_label = QLabel("BUJJI")
        self.title_label.setStyleSheet("font-weight: bold; font-size: 16px; color: white;")
        
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #ef4444; font-size: 14px;") # default offline
        
        btn_min = QPushButton("-")
        btn_min.setFixedSize(30, 30)
        btn_min.clicked.connect(self.showMinimized)
        btn_min.setStyleSheet("QPushButton { background: transparent; color: white; border: none; } QPushButton:hover { background: rgba(255,255,255,0.1); border-radius: 15px; }")
        
        btn_close = QPushButton("×")
        btn_close.setFixedSize(30, 30)
        btn_close.clicked.connect(QApplication.instance().quit)
        btn_close.setStyleSheet("QPushButton { background: transparent; color: white; border: none; font-size: 18px; } QPushButton:hover { background: #ef4444; border-radius: 15px; }")
        
        title_layout.addWidget(self.title_label)
        title_layout.addWidget(self.status_dot)
        title_layout.addStretch()
        title_layout.addWidget(btn_min)
        title_layout.addWidget(btn_close)
        
        main_layout.addWidget(self.title_bar)
        
        # Stacked Widget
        self.stacked_widget = QStackedWidget()
        main_layout.addWidget(self.stacked_widget)
        
        self._setup_login_ui()
        self._setup_chat_ui()
        
    def _setup_login_ui(self):
        login_page = QWidget()
        layout = QVBoxLayout(login_page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        logo = QLabel("BUJJI")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet("font-size: 48px; font-weight: bold; color: #7c3aed; margin-bottom: 20px;")
        
        form_widget = QWidget()
        form_widget.setFixedWidth(300)
        form_layout = QVBoxLayout(form_widget)
        
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Username")
        
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self.do_login)
        
        self.login_btn = QPushButton("Login")
        self.login_btn.clicked.connect(self.do_login)
        
        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #ef4444;")
        self.error_label.hide()
        
        form_layout.addWidget(self.username_input)
        form_layout.addWidget(self.password_input)
        form_layout.addWidget(self.login_btn)
        form_layout.addWidget(self.error_label)
        
        layout.addWidget(logo)
        layout.addWidget(form_widget)
        self.stacked_widget.addWidget(login_page)
        
    def _setup_chat_ui(self):
        chat_page = QWidget()
        layout = QVBoxLayout(chat_page)
        layout.setContentsMargins(0, 0, 0, 0)
        
        # Scroll Area for messages
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setStyleSheet("background: transparent;")
        
        self.messages_widget = QWidget()
        self.messages_widget.setStyleSheet("background: transparent;")
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.messages_layout.setContentsMargins(20, 20, 20, 20)
        
        self.scroll_area.setWidget(self.messages_widget)
        layout.addWidget(self.scroll_area)
        
        # Input Area
        input_frame = QFrame()
        input_frame.setStyleSheet("""
            QFrame {
                background: rgba(255, 255, 255, 0.03);
                border-top: 1px solid rgba(255, 255, 255, 0.05);
            }
        """)
        input_layout = QHBoxLayout(input_frame)
        input_layout.setContentsMargins(20, 15, 20, 15)
        
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Message Bujji...")
        self.chat_input.returnPressed.connect(self.send_message)
        
        send_btn = QPushButton("Send")
        send_btn.setFixedWidth(80)
        send_btn.clicked.connect(self.send_message)
        
        input_layout.addWidget(self.chat_input)
        input_layout.addWidget(send_btn)
        
        layout.addWidget(input_frame)
        
        # Status bar
        status_bar = QFrame()
        status_bar.setFixedHeight(24)
        status_bar.setStyleSheet("background: transparent;")
        status_layout = QHBoxLayout(status_bar)
        status_layout.setContentsMargins(20, 0, 20, 0)
        self.bottom_status = QLabel("Ready")
        self.bottom_status.setStyleSheet("color: rgba(255, 255, 255, 0.4); font-size: 11px;")
        status_layout.addWidget(self.bottom_status)
        layout.addWidget(status_bar)
        
        self.stacked_widget.addWidget(chat_page)
        
        # Thinking indicator
        self.thinking_label = QLabel("Bujji is thinking...")
        self.thinking_label.setStyleSheet("color: #7c3aed; font-style: italic; background: transparent;")
        self.thinking_label.hide()
        self.messages_layout.addWidget(self.thinking_label)
        
    def show_login(self):
        self.stacked_widget.setCurrentIndex(0)
        
    def show_chat(self):
        self.stacked_widget.setCurrentIndex(1)
        self.chat_input.setFocus()
        
    def set_status(self, online: bool):
        color = "#10b981" if online else "#ef4444"
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 14px;")
        if online:
            self.bottom_status.setText("Connected to Server")
        else:
            self.bottom_status.setText("Server Offline")
            
    def do_login(self):
        username = self.username_input.text()
        password = self.password_input.text()
        
        if not username or not password:
            self.error_label.setText("Please enter username and password")
            self.error_label.show()
            return
            
        self.login_btn.setEnabled(False)
        self.error_label.hide()
        
        try:
            self.api.login(username, password)
            self.show_chat()
        except Exception as e:
            self.error_label.setText(str(e))
            self.error_label.show()
        finally:
            self.login_btn.setEnabled(True)
            
    def send_message(self):
        msg = self.chat_input.text().strip()
        if not msg:
            return
            
        self.chat_input.clear()
        self.add_message('user', msg)
        self.show_thinking()
        
        self.chat_worker = ChatWorker(self.api, msg)
        self.chat_worker.response_ready.connect(self._on_response)
        self.chat_worker.error_occurred.connect(self._on_error)
        self.chat_worker.start()
        
    def _on_response(self, response: str, language: str):
        self.hide_thinking()
        self.add_message('bujji', response)
        
    def _on_error(self, error: str):
        self.hide_thinking()
        self.add_message('bujji', f"Error: {error}")
        
    def add_message(self, role: str, content: str):
        bubble = MessageBubble(role, content)
        wrapper_layout = QHBoxLayout()
        wrapper_layout.setContentsMargins(0, 0, 0, 0)
        
        if role == 'user':
            wrapper_layout.addStretch()
            wrapper_layout.addWidget(bubble)
        else:
            wrapper_layout.addWidget(bubble)
            wrapper_layout.addStretch()
            
        widget = QWidget()
        widget.setLayout(wrapper_layout)
        
        # Insert before thinking label
        count = self.messages_layout.count()
        self.messages_layout.insertWidget(count - 1, widget)
        
        # Scroll to bottom
        QTimer.singleShot(100, self._scroll_to_bottom)
        
    def _scroll_to_bottom(self):
        scrollbar = self.scroll_area.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        
    def show_thinking(self):
        self.thinking_label.show()
        self._scroll_to_bottom()
        
    def hide_thinking(self):
        self.thinking_label.hide()
        
    # Mouse events for frameless dragging
    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self.title_bar.geometry().contains(event.pos()):
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._drag_pos is not None and event.buttons() == Qt.MouseButton.LeftButton:
            delta = event.globalPosition().toPoint() - self._drag_pos
            self.move(self.pos() + delta)
            self._drag_pos = event.globalPosition().toPoint()
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._drag_pos = None
        event.accept()
