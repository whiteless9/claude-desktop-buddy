@echo off
cls
echo ========================================
echo   Claude Desktop Buddy - Flash Tool
echo ========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Make sure conda is activated.
    echo Run: conda activate base
    pause
    exit /b 1
)
echo [OK] Python found
python --version

echo.

pio --version >nul 2>&1
if errorlevel 1 (
    echo [INFO] PlatformIO not found. Installing...
    pip install platformio
    if errorlevel 1 (
        echo [ERROR] Failed to install PlatformIO.
        pause
        exit /b 1
    )
)
echo [OK] PlatformIO found
pio --version

echo.
echo [INFO] Scanning serial ports...
mode | findstr "COM"
if errorlevel 1 (
    echo [ERROR] No serial ports found.
    echo Make sure your board is plugged in and drivers are installed.
    pause
    exit /b 1
)

echo.
set /p PORT="Enter COM port (e.g. COM3): "
if "%PORT%"=="" set PORT=COM3

echo.
echo ========================================
echo   Building and flashing to %PORT%
echo ========================================

echo.
echo [1/2] Building firmware...
platformio run
if errorlevel 1 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)
echo [OK] Build successful

echo.
echo [2/2] Flashing to device...
platformio run -t upload --upload-port %PORT%
if errorlevel 1 (
    echo [ERROR] Flash failed. Common causes:
    echo   - Port in use, close other serial monitors
    echo   - Wrong COM port selected
    echo   - Driver issue, check Device Manager
    pause
    exit /b 1
)

echo.
echo ========================================
echo   Flash successful! Device ready.
echo ========================================
echo.
echo Next steps in Claude Desktop app:
echo   1. Enable Developer Mode: Help -> Troubleshooting -> Enable Developer Mode
echo   2. Connect: Developer -> Open Hardware Buddy... -> Connect
echo.
pause
