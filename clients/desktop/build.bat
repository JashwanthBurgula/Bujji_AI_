@echo off
echo Building Bujji Desktop App...
pip install pyinstaller
pyinstaller --onefile --windowed --name=Bujji --icon=assets\bujji.ico clients\desktop\main.py
echo Done! Find Bujji.exe in dist/
pause
