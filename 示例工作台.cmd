@echo off
setlocal
chcp 65001 >nul
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0tools\desk.py" --demo %*
if errorlevel 1 pause
