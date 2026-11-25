@echo off
rem Starts the Home Wi-Fi Dashboard. The first time, your browser opens the setup wizard.
rem Close this window to stop the dashboard.
setlocal
cd /d "%~dp0"
title Home Wi-Fi Dashboard

set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo   Python 3.8 or newer is needed, and it was not found on this PC.
  echo.
  echo   Install it from https://www.python.org/downloads/
  echo   ^(tick "Add python.exe to PATH" on the first screen^), or run:
  echo       winget install Python.Python.3.12
  echo   Then double-click this file again.
  echo.
  pause
  exit /b 1
)

%PY% server.py %*
if errorlevel 1 (
  echo.
  echo   The dashboard stopped with an error. The message above says why.
  pause
)
