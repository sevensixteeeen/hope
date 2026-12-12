@echo off
REM Double-click this file to start Hope (after following the README setup once).
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" run_hope.py %*
) else (
    start "" pythonw run_hope.py %*
)
