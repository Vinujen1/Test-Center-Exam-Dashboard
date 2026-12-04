@echo off
REM Test Centre - health check (read-only)
REM Double-click this file. Uses Windows PowerShell; changes no Windows settings.
title Test Centre - health check (read-only)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0diagnose.ps1"
echo.
pause
