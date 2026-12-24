@echo off
setlocal
cd /d "%~dp0"
python services\port_mqtt_readonly.py --stop
if errorlevel 1 pause
