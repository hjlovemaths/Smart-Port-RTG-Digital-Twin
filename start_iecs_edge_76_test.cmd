@echo off
setlocal
cd /d "%~dp0" || exit /b 1
chcp 65001 >nul
python -X utf8 -u services\iecs_motion_fleet.py %*
exit /b %errorlevel%
