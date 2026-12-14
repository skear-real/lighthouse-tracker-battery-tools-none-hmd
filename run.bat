@echo off
setlocal
cd /d "%~dp0"
title Tracker Battery Tools

rem ---- 有现成 exe 就直接跑 exe（无 Python 依赖，无控制台）----
if exist "%~dp0dist\TrackerBattery.exe" goto runexe
if exist "%USERPROFILE%\Apps\TrackerBattery\TrackerBattery.exe" goto runinstalled
goto source

:runexe
start "" "%~dp0dist\TrackerBattery.exe" %*
exit /b 0

:runinstalled
start "" "%USERPROFILE%\Apps\TrackerBattery\TrackerBattery.exe" %*
exit /b 0

:source
rem ---- 源码方式：优先 WorkBuddy 自带 Python，其次系统 python / py ----
set "PYEXE=C:\Users\33283\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if exist "%PYEXE%" goto checkdeps

set "PYEXE=python"
python -c "import sys" >nul 2>nul
if not errorlevel 1 goto checkdeps

set "PYEXE=py"
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 goto checkdeps

echo [ERROR] Python 3 not found.
echo Install Python 3.9+ from https://www.python.org/downloads/
pause
exit /b 1

:checkdeps
"%PYEXE%" -c "import openvr" >nul 2>nul
if not errorlevel 1 goto run
echo [i] openvr not installed, installing ...
"%PYEXE%" -m pip install openvr
if errorlevel 1 (
  echo [!] Install failed. Run manually: pip install openvr
  pause
  exit /b 1
)

:run
"%PYEXE%" app.py %*
echo.
pause
