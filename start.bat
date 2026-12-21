@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Virtuele omgeving ^(.venv^) niet gevonden. Wordt nu automatisch aangemaakt...
    python -m venv .venv
    if errorlevel 1 (
        echo Fout: Python niet gevonden. Installeer eerst Python 3.11+ via python.org.
        pause
        exit /b 1
    )
    echo Dependencies installeren uit requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Fout bij het installeren van requirements.txt.
        pause
        exit /b 1
    )
)
".venv\Scripts\python.exe" run.py
pause
