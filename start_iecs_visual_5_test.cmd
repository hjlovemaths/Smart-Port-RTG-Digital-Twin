@echo off
setlocal
cd /d "%~dp0" || exit /b 1
chcp 65001 >nul
python -X utf8 -u services\iecs_test_peer.py --local-visual-fleet --timeout 900 %*
set "iecs_result=%ERRORLEVEL%"
if /i "%~1"=="--help" exit /b %iecs_result%
if /i "%~1"=="-h" exit /b %iecs_result%
pause
exit /b %iecs_result%
