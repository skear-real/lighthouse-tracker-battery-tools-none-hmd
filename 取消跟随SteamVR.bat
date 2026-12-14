@echo off
chcp 65001 >nul
title 取消「跟随 SteamVR」

set "EXE=%~dp0TrackerBattery.exe"
if not exist "%EXE%" set "EXE=%LOCALAPPDATA%\..\Apps\TrackerBattery\TrackerBattery.exe"

if not exist "%EXE%" (
  echo 找不到 TrackerBattery.exe，请把本文件放在程序同一目录。
  pause
  exit /b 1
)

echo 正在停止后台守候...
"%EXE%" --daemon-stop
echo 正在取消开机自启...
"%EXE%" --autostart remove
echo.
echo 完成。电量窗口不再自动开关，双击桌面图标照常手动打开。
pause
