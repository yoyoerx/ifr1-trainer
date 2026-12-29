@echo off
rem Starts the BeyondATC flight planner, then (after an administrator prompt) the BeyondATC link.
cd /d "%~dp0.."
set "PY=%LocalAppData%\Programs\Python\Python313\python.exe"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
start "BATC flight planner" /min "%PY%" -m batc
set "S=%CD%\batc\link.ps1"
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File \"' + $env:S + '\"')"
