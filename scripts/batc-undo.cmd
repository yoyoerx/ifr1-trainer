@echo off
rem Removes the hosts entries and certificate if the link window was closed without pressing Q.
cd /d "%~dp0.."
set "S=%CD%\batc\link.ps1"
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File \"' + $env:S + '\" -Undo')"
