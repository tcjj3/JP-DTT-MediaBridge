@echo off
setlocal
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
  echo [ERROR] Run start.bat and install-language-full.bat first.
  pause
  exit /b 1
)

call .venv\Scripts\activate.bat
python tools\prepare_language_models.py --root models
pause
