@echo off
title Suno Local Launcher
cd /d %~dp0
chcp 65001 >nul

python launcher.py --desktop %*
if errorlevel 1 (
  echo.
  echo [Launcher] Exit code %errorlevel% - check messages above.
  echo [Launcher] If python is not found: install Python 3.10+ and add it to PATH.
  pause
)
