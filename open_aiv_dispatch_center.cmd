@echo off
setlocal
python "%~dp0omniverse\scripts\launch_sim2real_omniverse.py" --aiv-dispatch-center
if errorlevel 1 pause
