@echo off
setlocal
chcp 65001 >nul
title Freefall On-Prem - Offline check
if not exist "%~dp0runtime\python.exe" goto missing
if not exist "%~dp0runtime\start.py" goto missing
"%~dp0runtime\python.exe" -I -B -u -X utf8 "%~dp0runtime\start.py" --self-test
set "result=%errorlevel%"
if not "%result%"=="0" echo Check failed. Extract the entire verified ZIP into a fresh, short local folder and try again.
echo.
pause
exit /b %result%
:missing
echo Missing files. Right-click the ZIP and choose Extract All before running Freefall.
pause
exit /b 1
