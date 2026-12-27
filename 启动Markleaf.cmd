@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "dist\Markleaf\Markleaf.exe" (
    start "" "dist\Markleaf\Markleaf.exe" %*
    exit /b
)
if not exist ".venv\Scripts\pythonw.exe" (
    python -m venv .venv
    if errorlevel 1 goto error
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto error
)
start "" ".venv\Scripts\pythonw.exe" main.py %*
exit /b
:error
echo Please install Python 3.11 or newer and check the network.
pause
exit /b 1
