@echo off
setlocal
set "PYTHONUTF8=1"
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  set "PY=python"
) else (
  set "PY=py -3"
)
if not exist .env (
  echo Run setup.bat first.
  pause
  exit /b 1
)
%PY% bot.py
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
