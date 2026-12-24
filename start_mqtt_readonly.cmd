@echo off
setlocal
cd /d "%~dp0"
python services\port_mqtt_readonly.py --choose-mqtt %*
if errorlevel 1 pause
