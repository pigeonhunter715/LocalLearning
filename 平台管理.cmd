@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0tools\desk.py" --platforms %*
if errorlevel 1 pause
