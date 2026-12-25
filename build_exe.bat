@echo off
title Build SocksDroidProxyManager.exe
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --onefile --windowed --name SocksDroidProxyManager desktop_app.py
if %ERRORLEVEL% NEQ 0 (
    echo Build FAILED!
    pause
    exit /b %ERRORLEVEL%
)
copy /Y "dist\SocksDroidProxyManager.exe" "SocksDroidProxyManager.exe" >nul
echo Build SUCCESS: %cd%\SocksDroidProxyManager.exe
pause
