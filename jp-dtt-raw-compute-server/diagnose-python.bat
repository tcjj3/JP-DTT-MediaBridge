@echo off
setlocal
cd /d "%~dp0"
echo ===== Python launcher inventory =====
where py 2>nul
py -0p 2>nul
echo.
echo ===== Python 3.12 =====
py -3.12 -c "import platform,struct,sys; print(sys.version); print(sys.executable); print(platform.platform()); print('bits=',struct.calcsize('P')*8)" 2>&1
echo.
echo ===== Python 3.11 =====
py -3.11 -c "import platform,struct,sys; print(sys.version); print(sys.executable); print(platform.platform()); print('bits=',struct.calcsize('P')*8)" 2>&1
echo.
echo ===== Generic Python =====
where python 2>nul
python -c "import platform,struct,sys; print(sys.version); print(sys.executable); print(platform.platform()); print('bits=',struct.calcsize('P')*8)" 2>&1
echo.
pause
