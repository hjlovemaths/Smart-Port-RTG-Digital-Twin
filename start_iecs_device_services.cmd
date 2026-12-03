@echo off
setlocal
cd /d "%~dp0"
start "IECS Edge STS01" "%ComSpec%" /k python -u services\iecs_device_service.py STS01
start "IECS Edge RTG05" "%ComSpec%" /k python -u services\iecs_device_service.py RTG05
start "IECS Edge AIV01" "%ComSpec%" /k python -u services\iecs_device_service.py AIV01
endlocal
