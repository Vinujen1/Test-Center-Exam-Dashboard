@echo off
REM Test Centre - stop the kiosk and Staff Portal (stays stopped until Start)
REM Double-click this file. Uses Windows PowerShell; changes no Windows settings.
title Test Centre - stop the kiosk and Staff Portal (stays stopped until Start)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-services.ps1"
echo.
pause
