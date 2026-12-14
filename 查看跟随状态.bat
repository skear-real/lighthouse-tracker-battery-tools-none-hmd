@echo off
chcp 65001 >nul
title 查看跟随状态

set "EXE=%~dp0TrackerBattery.exe"
if not exist "%EXE%" set "EXE=%LOCALAPPDATA%\..\Apps\TrackerBattery\TrackerBattery.exe"

if not exist "%EXE%" (
  echo 找不到 TrackerBattery.exe，请把本文件放在程序同一目录。
  pause
  exit /b 1
)

"%EXE%" --status
set "ST=%LOCALAPPDATA%\TrackerBattery\status.txt"
if exist "%ST%" (
  echo.
  type "%ST%"
) else (
  echo.
  echo 未读到状态文件，请看日志：
  echo   %LOCALAPPDATA%\TrackerBattery\last_run.log
)
echo.
pause
