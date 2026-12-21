@echo off
setlocal
cd /d "%~dp0"
if not exist .env copy /y .env.example .env >nul
.venv\Scripts\python.exe -c "from worker import SETTINGS,ensure_dirs; ensure_dirs(); print('Shared Folder fallback path OK:', SETTINGS.bridge_root)"
pause
