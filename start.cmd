@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -B app.py
if errorlevel 1 pause
