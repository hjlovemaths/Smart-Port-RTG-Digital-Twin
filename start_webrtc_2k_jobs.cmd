@echo off
setlocal
cd /d "%~dp0" || exit /b 1
python "omniverse\scripts\launch_kit_webrtc.py" --width 2560 --height 1440 --fps 60 --render-profile quality --start-edge-jobs %*
exit /b %errorlevel%
