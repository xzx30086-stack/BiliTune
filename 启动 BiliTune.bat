@echo off
setlocal
cd /d "%~dp0"
echo Starting BiliTune...
if exist ".\node_modules\.bin\electron.cmd" (
  call ".\node_modules\.bin\electron.cmd" .
) else (
  call npx electron .
)
if errorlevel 1 (
  echo.
  echo BiliTune exited with error code %errorlevel%.
  pause
)
endlocal
