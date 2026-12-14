@echo off
setlocal
cd /d "%~dp0"
python -u services\iecs_scheduler.py --with-devices %*
exit /b %errorlevel%
