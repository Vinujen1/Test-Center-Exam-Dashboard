@echo off
REM Test Centre - start the kiosk and Staff Portal
REM Double-click this file. Uses Windows PowerShell; changes no Windows settings.
title Test Centre - start the kiosk and Staff Portal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-services.ps1"
echo.
pause
