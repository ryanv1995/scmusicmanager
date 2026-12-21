@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Virtuele omgeving niet gevonden. Maak eerst .venv aan en installeer requirements.txt.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" run.py
pause
