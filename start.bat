@echo off
REM =====================================================================
REM  Phonemote - start the server
REM =====================================================================
REM  Double-click this file to start the server and use Phonemote from the
REM  browser of this PC or from your phone on the same Wi-Fi network.
REM
REM  The phone must be on the same Wi-Fi network. The first time, allow
REM  Python in the Windows firewall when it asks.
REM
REM  Pass --no-pause to start it in the background (used by the scheduled
REM  task installed with install-task.ps1).
REM =====================================================================
setlocal
cd /d "%~dp0"
title Phonemote - server

REM -- Check that this folder is complete --------------------------------
if not exist "server.py" (
    echo.
    echo   [ERROR] server.py not found in this folder.
    echo           This file must be next to server.py, qr.py and config.json.
    echo.
    pause
    exit /b 1
)

REM -- Check Python 3.12 --------------------------------------------------
where py >nul 2>&1
if errorlevel 1 (
    echo.
    echo   [ERROR] The Python launcher "py" was not found.
    echo           Install Python 3.12 from:
    echo           https://www.python.org/downloads/
    echo           Make sure to check "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
)

py -3.12 -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo.
    echo   [ERROR] Python 3.12 is not installed or is not registered
    echo           with the Windows launcher "py".
    echo           Install it from https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

REM -- Browser shortcut ---------------------------------------------------
REM  The browser opens only if this window stays open (Ctrl+C to stop).
REM  Pass --no-pause to run it in the background without opening anything.
set "PAUSE=1"
if /i "%~1"=="--no-pause" set "PAUSE=0"

REM  Read port and token from config.json. The server creates that file on
REM  the first run; if it is missing or unreadable, the defaults are used.
set "PORT=8765"
set "TOKEN="
if "%PAUSE%"=="1" (
    for /f "usebackq delims=" %%P in (`py -3.12 -c "import json;print(json.load(open('config.json',encoding='utf-8')).get('port',8765))" 2^>nul`) do set "PORT=%%P"
    for /f "usebackq delims=" %%T in (`py -3.12 -c "import json;print(json.load(open('config.json',encoding='utf-8')).get('token',''))" 2^>nul`) do set "TOKEN=%%T"
)

echo.
echo   ============================================================
echo    Phonemote
echo    Remote control of this PC from your phone
echo   ============================================================
echo.
echo   Folder:      %~dp0
echo   Local URL:   http://127.0.0.1:%PORT%
if defined TOKEN echo   Token:       %TOKEN%
echo.
echo   From the phone, open the address printed by the server below
echo   (something like http://192.168.x.x:%PORT%/?t=...).
echo   It must be on the SAME Wi-Fi network as this PC.
echo.
echo   If the phone does not connect, check the Windows firewall:
echo   the first time, allow Python in the private network.
echo.

REM -- Open the browser after 2 seconds (server starting up) --------------
if "%PAUSE%"=="1" (
    echo   Opening the browser in 2 seconds...
    start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:%PORT%/?t=%TOKEN%'"
)

echo   Starting the server (press Ctrl+C to stop it)...
echo.

py -3.12 server.py
set "CODE=%ERRORLEVEL%"

echo.
if not "%CODE%"=="0" (
    echo   [ERROR] The server stopped with code %CODE%.
    echo           Common causes:
    echo             - Port %PORT% is already in use by another program.
    echo               Close that program or change "port" in config.json.
    echo             - A fatal error happened; see the message above.
) else (
    echo   Server stopped.
)

if "%PAUSE%"=="1" pause
exit /b %CODE%
