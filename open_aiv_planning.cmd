@echo off
setlocal
python "%~dp0omniverse\scripts\launch_sim2real_omniverse.py" --aiv
if errorlevel 1 pause
endlocal
