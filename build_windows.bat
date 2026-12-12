@echo off
REM Builds a stand-alone Hope app in dist\Hope\Hope.exe (no Python needed to run it).
REM Run this from the Hope folder after the README setup steps.
cd /d "%~dp0"
call .venv\Scripts\activate.bat || goto :error
pip install -r requirements-dev.txt || goto :error
pyinstaller --noconfirm --windowed --name Hope ^
    --collect-all tkinterdnd2 ^
    --hidden-import comtypes.client ^
    run_hope.py || goto :error
echo.
echo Done! Hope is in dist\Hope\Hope.exe
goto :eof
:error
echo Build failed. See the messages above.
exit /b 1
