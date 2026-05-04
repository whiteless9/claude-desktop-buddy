@echo off
setlocal
set "PIDFILE=%LOCALAPPDATA%\claude-buddy-bridge\daemon.pid"

if not exist "%PIDFILE%" (
    echo no pid file at %PIDFILE%
    echo trying to find pythonw running daemon.py...
    for /f "tokens=2" %%p in ('tasklist /v /fi "imagename eq pythonw.exe" /fo csv ^| findstr /i "daemon.py"') do taskkill /F /PID %%~p
    goto :end
)

set /p PID=<"%PIDFILE%"
taskkill /F /PID %PID% >nul 2>nul
del "%PIDFILE%" >nul 2>nul

:end
echo daemon stopped. Desktop may now reconnect via Hardware Buddy.
endlocal
