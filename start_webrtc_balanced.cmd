@echo off
setlocal
python "%~dp0omniverse\scripts\launch_kit_webrtc.py" --width 1920 --height 1080 --fps 60 --render-profile adaptive %*
if errorlevel 1 pause
endlocal
