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
  echo [ERROR] Basic language dependency installation failed.
  pause
  exit /b 1
)

REM RTX 5090 / Blackwell requires a current CUDA 12.8-compatible PyTorch build.
python -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 (
  echo [ERROR] PyTorch CUDA 12.8 installation failed.
  pause
  exit /b 1
)
python -m pip install -r requirements-language-full.txt
if errorlevel 1 (
  echo [ERROR] Full language dependency installation failed.
  pause
  exit /b 1
)

echo.
echo Full language dependencies installed.
echo Run prepare-language-models.bat to download the optional NLLB fallback.
pause
