@echo off
setlocal
echo.
echo Kimi Code ^<-^> Buddy bridge: starting shared daemon
echo.
echo BLE only allows ONE central. Before continuing:
echo   1) Open Claude Desktop's Hardware Buddy window (if paired)
echo   2) Click 'Forget' or close the Connect window so Desktop releases the device
echo.
pause >nul

set "SCRIPTDIR=%~dp0..\cli_bridge\"
set "PYW=pythonw.exe"
where %PYW% >nul 2>nul || set "PYW=python.exe"

start "" /B %PYW% "%SCRIPTDIR%daemon.py"

echo.
echo daemon launched.
echo log: %%LOCALAPPDATA%%\claude-buddy-bridge\daemon.log
echo http: http://127.0.0.1:8765/approve
echo.
echo Stop later with bridge_off.bat.
endlocal
