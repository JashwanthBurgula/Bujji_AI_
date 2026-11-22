@echo off
:: run.bat -- launch Bujji Phase 1.5 voice loop
:: Always run from D:\Bujji_AI\backend\

cd /d %~dp0
python -c "import sys; sys.path.insert(0, r'%~dp0'); exec(open(r'%~dp0voice_loop.py').read())" %*

:: Or use explicit entry point (works the same):
:: python -c "import sys; sys.path.insert(0, '.'); import voice_loop; voice_loop.run_voice_loop()" %*
