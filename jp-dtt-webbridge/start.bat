@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python launcher py.exe was not found.
  pause
  exit /b 1
)

if not exist .venv (
  echo Creating virtual environment...
  py -3.11 -m venv .venv
  if errorlevel 1 py -3 -m venv .venv
)

call .venv\Scripts\activate.bat
if not exist .env (
  copy /y .env.example .env >nul
  echo [JP-DTT] Created .env from .env.example.
)
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python run.py %*
pause
