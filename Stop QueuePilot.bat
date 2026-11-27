@echo off
rem Double-click to stop QueuePilot (app and databases).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launch.ps1" stop %*
