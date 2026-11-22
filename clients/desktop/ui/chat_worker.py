from PyQt6.QtCore import QThread, pyqtSignal
from clients.desktop.ui.api_client import BujjiApiClient

class ChatWorker(QThread):
    response_ready = pyqtSignal(str, str)  # response text, language
    error_occurred = pyqtSignal(str)       # error message
    
    def __init__(self, api: BujjiApiClient, message: str, language: str = 'auto'):
        super().__init__()
        self.api = api
        self.message = message
        self.language = language
    
    def run(self):
        try:
            result = self.api.send_chat(self.message, self.language)
            self.response_ready.emit(result.get('response', 'No response'), result.get('language', 'en'))
        except Exception as e:
            self.error_occurred.emit(str(e))
