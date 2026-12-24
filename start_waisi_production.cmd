@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
if exist "D:\Software\anaconda3\python.exe" set "PY=D:\Software\anaconda3\python.exe"
set "BLOCK=auto"
if not "%~1"=="" if /i not "%~1"=="--workers" set "BLOCK=%~1"
"%PY%" services\port_mqtt_readonly.py --full --choose-mqtt --open-viewer --block "%BLOCK%" --workers
if errorlevel 1 (
    pause
    exit /b 1
)
