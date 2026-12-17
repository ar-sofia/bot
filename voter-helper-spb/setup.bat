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
%PY% -c "import sys; assert sys.version_info >= (3,10), 'Python 3.10+ is required'; import sqlite3"
if errorlevel 1 (
  echo Install Python 3.10+ from https://www.python.org/downloads/ and enable PATH.
  pause
  exit /b 1
)
if not exist .env copy .env.example .env >nul
%PY% -m voterbot check
if errorlevel 1 (
  pause
  exit /b 1
)
echo Setup complete. Configure TELEGRAM_BOT_TOKEN in .env, then use run.bat.
start "" notepad.exe ".env"
pause
