import json, os, requests, keyring
from PyQt6.QtCore import QObject, pyqtSignal, QThread, QRunnable, QThreadPool
from pathlib import Path

CONFIG_FILE = Path.home() / '.bujji' / 'desktop_config.json'

class BujjiApiClient(QObject):
    SERVER_URL = 'http://localhost:8000'
    
    def __init__(self):
        super().__init__()
        self.token = self._load_token()
        self.user = self._load_user()
    
    def _load_token(self) -> str | None:
        """Load JWT from keyring."""
        return keyring.get_password('bujji', 'access_token')
    
    def _save_token(self, token: str, user: dict):
        keyring.set_password('bujji', 'access_token', token)
        CONFIG_FILE.parent.mkdir(exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(user))
        self.token = token
        self.user = user
    
    def _load_user(self) -> dict | None:
        if CONFIG_FILE.exists():
            return json.loads(CONFIG_FILE.read_text())
        return None
    
    @property
    def headers(self) -> dict:
        return {'Authorization': f'Bearer {self.token}', 'Content-Type': 'application/json'}
    
    @property
    def is_logged_in(self) -> bool:
        return bool(self.token)
    
    def login(self, username: str, password: str) -> dict:
        """Login and save token. Returns user dict or raises."""
        try:
            response = requests.post(f"{self.SERVER_URL}/api/v1/auth/login", 
                                     data={'username': username, 'password': password})
            response.raise_for_status()
            data = response.json()
            token = data.get('access_token')
            user_info = data.get('user', {'username': username})
            if token:
                self._save_token(token, user_info)
                return user_info
            else:
                raise ValueError("No access token received")
        except requests.RequestException as e:
            raise Exception(f"Login failed: {str(e)}")
    
    def logout(self):
        try:
            keyring.delete_password('bujji', 'access_token')
        except keyring.errors.PasswordDeleteError:
            pass
        CONFIG_FILE.unlink(missing_ok=True)
        self.token = None
        self.user = None
    
    def send_chat(self, message: str, language: str = 'auto') -> dict:
        """Send chat message, return response dict."""
        try:
            response = requests.post(f"{self.SERVER_URL}/api/v1/chat", 
                                     json={'message': message, 'language': language},
                                     headers=self.headers)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            raise Exception(f"Chat failed: {str(e)}")
    
    def get_history(self) -> list:
        try:
            response = requests.get(f"{self.SERVER_URL}/api/v1/chat/history", headers=self.headers)
            response.raise_for_status()
            return response.json()
        except:
            return []
    
    def get_memories(self) -> list:
        try:
            response = requests.get(f"{self.SERVER_URL}/api/v1/memories", headers=self.headers)
            response.raise_for_status()
            return response.json()
        except:
            return []
    
    def get_notes(self) -> list:
        try:
            response = requests.get(f"{self.SERVER_URL}/api/v1/notes", headers=self.headers)
            response.raise_for_status()
            return response.json()
        except:
            return []
    
    def get_reminders(self) -> list:
        try:
            response = requests.get(f"{self.SERVER_URL}/api/v1/reminders", headers=self.headers)
            response.raise_for_status()
            return response.json()
        except:
            return []
    
    def get_system_info(self) -> dict:
        try:
            response = requests.get(f"{self.SERVER_URL}/api/v1/system/info", headers=self.headers)
            response.raise_for_status()
            return response.json()
        except:
            return {}
    
    def is_server_online(self) -> bool:
        try:
            r = requests.get(f'{self.SERVER_URL}/api/v1/system/status', timeout=2)
            return r.status_code == 200
        except:
            return False

api = BujjiApiClient()
