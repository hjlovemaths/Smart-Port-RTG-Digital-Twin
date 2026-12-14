@echo off
setlocal
cd /d "%~dp0" || exit /b 1
chcp 65001 >nul
python -X utf8 -u services\iecs_edge_orders.py %*
set "iecs_result=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %iecs_result%
