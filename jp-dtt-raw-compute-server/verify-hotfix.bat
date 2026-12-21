@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment not found. Run start-worker.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m py_compile worker.py
if errorlevel 1 goto :fail
".venv\Scripts\python.exe" tools\self_test_hotfix.py
if errorlevel 1 goto :fail
echo.
echo Hotfix verification passed.
pause
exit /b 0
:fail
echo.
echo Hotfix verification failed.
pause
exit /b 1
