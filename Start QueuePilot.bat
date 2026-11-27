@echo off
rem Double-click to start QueuePilot in the background and open the dashboard.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launch.ps1" start %*
