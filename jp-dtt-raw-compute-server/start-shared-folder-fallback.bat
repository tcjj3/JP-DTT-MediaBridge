@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run start-worker.bat once to create the virtual environment.
  pause
  exit /b 2
)
.venv\Scripts\python.exe worker.py --shared-folder %*
pause
