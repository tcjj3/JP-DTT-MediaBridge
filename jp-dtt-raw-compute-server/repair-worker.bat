@echo off
setlocal
cd /d "%~dp0"
echo This will delete only the local .venv and rebuild it with Python 3.12/3.11.
if exist .venv rmdir /s /q .venv
call start-worker.bat
