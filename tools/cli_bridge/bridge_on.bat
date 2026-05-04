@echo off
setlocal
echo.
echo Claude Code ^<-^> Buddy bridge: starting daemon
echo.
echo BLE only allows ONE central. Before continuing:
echo   1) Open Claude Desktop's Hardware Buddy window
echo   2) Click 'Forget' or close the Connect window so Desktop releases the device
echo.
pause >nul

set "PYW=pythonw.exe"
where %PYW% >nul 2>nul || set "PYW=python.exe"

start "" /B %PYW% "%~dp0daemon.py"

echo.
echo daemon launched.
echo log: %LOCALAPPDATA%\claude-buddy-bridge\daemon.log
echo http: http://127.0.0.1:8765/approve
echo.
echo Stop later with bridge_off.bat (must stop before Desktop reconnects).
endlocal
