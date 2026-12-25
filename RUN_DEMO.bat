@echo off
rem AI-assisted Data Migration Validation demo - Contoso Retail (fictional data)
rem Uses Python 3.12 from the default per-user install if present, otherwise "python" on PATH.
rem Set NO_BROWSER=1 to start the server without opening a browser tab.
setlocal
cd /d "%~dp0"
title Contoso Retail - migration validation demo

set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
echo Using Python: %PY%

if not exist "data\lakehouse.db" goto :generate
if not exist "data\reports\lakehouse_report_export.csv" goto :generate
goto :serve

:generate
echo Generating fictional demo data ...
"%PY%" generate_data.py
if errorlevel 1 goto :error

:serve
if not defined NO_BROWSER start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8765'"
echo.
echo Demo: http://127.0.0.1:8765   (close this window or press Ctrl+C to stop)
"%PY%" server.py
goto :eof

:error
echo Data generation failed - see the message above.
pause
exit /b 1
