@echo off
chcp 65001 >nul
title 启用「跟随 SteamVR」

set "EXE=%~dp0TrackerBattery.exe"
if not exist "%EXE%" set "EXE=%LOCALAPPDATA%\..\Apps\TrackerBattery\TrackerBattery.exe"

if not exist "%EXE%" (
  echo 找不到 TrackerBattery.exe，请把本文件放在程序同一目录。
  pause
  exit /b 1
)

echo 正在设置开机自启...
"%EXE%" --autostart install
echo 正在启动后台守候...
start "" "%EXE%" --daemon
echo.
echo 完成。之后开机就在后台守候：
echo   - SteamVR 启动  -> 自动弹出电量窗口
echo   - SteamVR 关闭  -> 自动收走窗口
echo.
echo 想看当前状态：双击「查看跟随状态.bat」
pause
