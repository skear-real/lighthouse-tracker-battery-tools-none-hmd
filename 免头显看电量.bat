@echo off
chcp 65001 >nul
title 免头显查看电量

set "EXE=%~dp0TrackerBattery.exe"
if not exist "%EXE%" set "EXE=%LOCALAPPDATA%\..\Apps\TrackerBattery\TrackerBattery.exe"

if not exist "%EXE%" (
  echo 找不到 TrackerBattery.exe，请把本文件放在程序同一目录。
  pause
  exit /b 1
)

echo 正在启动 SteamVR 核心进程（不需要头显，也不会弹出 SteamVR 界面）...
start "" "%EXE%" --headless
echo.
echo 窗口马上会出来。关掉窗口后，这个临时拉起的 SteamVR 核心进程也会自动关闭。
echo 如果你本来就要开 SteamVR 玩，建议直接开 SteamVR，别用这个。
timeout /t 4 >nul
