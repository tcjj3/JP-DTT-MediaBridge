@echo off
setlocal
set "ROOT=D:\JP-DTT-ComputeBridge"
for %%D in (inbox working outbox payloads cancelled failed heartbeat logs) do (
  if not exist "%ROOT%\%%D" mkdir "%ROOT%\%%D"
)
echo Prepared %ROOT%
pause
