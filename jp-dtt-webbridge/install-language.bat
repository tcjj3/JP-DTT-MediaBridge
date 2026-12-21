@echo off
setlocal
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
  echo [ERROR] Run start.bat once before installing language components.
  pause
  exit /b 1
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements-language.txt
if errorlevel 1 (
  echo [ERROR] Language dependency installation failed.
  pause
  exit /b 1
)

echo.
echo Basic multilingual ASR components installed.
echo Restart JP-DTT WebBridge, then enable subtitles in the page.
echo The Whisper model will download on first use.
pause
