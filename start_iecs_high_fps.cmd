@echo off
setlocal
python "%~dp0omniverse\scripts\launch_kit_webrtc.py" --iecs-primary --width 1920 --height 1080 --fps 120 --render-profile quality %*
if errorlevel 1 pause
endlocal
