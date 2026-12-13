@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
if "%~1"=="" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0tools\menu.py"
  exit /b
)
"%~dp0.venv\Scripts\python.exe" "%~dp0learn.py" %*
exit /b %errorlevel%
