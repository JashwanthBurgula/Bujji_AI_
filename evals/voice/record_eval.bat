@echo off
cd /d D:\AI_Bujji\Bujji_AI
echo Starting Bujji P1.6 Personal Voice Eval Recorder (resumable)...
backend\venv\Scripts\python.exe evals\voice\record_set.py %*
pause
