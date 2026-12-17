@echo off
setlocal
set "PYTHONUTF8=1"
cd /d "%~dp0"
chcp 65001 >nul
where py >nul 2>&1
if errorlevel 1 (
  python -m voterbot demo
) else (
  py -3 -m voterbot demo
)
pause
