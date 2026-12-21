@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Start WebBridge once first so the virtual environment is created.
  pause
  exit /b 1
)
.venv\Scripts\python.exe tools\check_compute_bridge.py
pause
