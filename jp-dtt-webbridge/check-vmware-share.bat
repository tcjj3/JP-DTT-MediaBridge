@echo off
setlocal
set "SHARE=\\vmware-host\Shared Folders\JP-DTT-ComputeBridge"
echo Checking %SHARE%
if not exist "%SHARE%" (
  echo [FAIL] VMware shared folder not found.
  echo Enable Shared Folders in VMware settings and install VMware Tools.
  pause
  exit /b 1
)
for %%D in (inbox working outbox payloads cancelled failed heartbeat logs) do (
  if not exist "%SHARE%\%%D" mkdir "%SHARE%\%%D"
)
echo [OK] ComputeBridge share is accessible.
dir "%SHARE%\heartbeat"
pause
