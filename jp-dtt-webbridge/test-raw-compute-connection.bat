@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe tools\test_raw_compute_connection.py %*
) else (
  py -3 tools\test_raw_compute_connection.py %*
)
pause
