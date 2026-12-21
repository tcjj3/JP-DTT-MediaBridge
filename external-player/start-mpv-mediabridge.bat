@echo off
setlocal
if "%~1"=="" (
  echo Usage: start-mpv-mediabridge.bat ^<media-file^>
  echo For advanced options run: python mpv_mediabridge.py --help
  exit /b 2
)
python "%~dp0mpv_mediabridge.py" --launch "%~1"
