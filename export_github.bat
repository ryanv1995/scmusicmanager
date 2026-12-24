@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" scripts\export_github.py
pause
