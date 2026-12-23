@echo off
setlocal
chcp 65001 >nul
title Nova - Offline check
if not exist "%~dp0runtime\python.exe" goto missing
if not exist "%~dp0runtime\start.py" goto missing
echo Nova will time 20 local scrolls inside its test window.
echo A model check also sends 1 warm-up and 20 fixed text requests to your saved server.
echo In Nova.exe you can review the exact destination before testing.
choice /C YN /M "Include your saved model"
if errorlevel 3 exit /b 1
if errorlevel 2 goto local
if not errorlevel 1 exit /b 1
"%~dp0runtime\python.exe" -I -B -u -X utf8 "%~dp0runtime\start.py" --self-test-model
goto finished
:local
"%~dp0runtime\python.exe" -I -B -u -X utf8 "%~dp0runtime\start.py" --self-test
:finished
set "result=%errorlevel%"
if "%result%"=="3" echo Functional checks completed. One or more scrolls missed the 100 ms target.
if not "%result%"=="0" if not "%result%"=="3" echo Check failed. See the message above.
echo.
pause
exit /b %result%
:missing
echo Missing files. Right-click the ZIP and choose Extract All before running Nova.
pause
exit /b 1
