@echo off
setlocal
chcp 65001 >nul
title Nova - Check inference server
set "python=%~dp0..\Nova\runtime\python.exe"
if not exist "%python%" goto missing
if not exist "%~dp0check_model.py" goto missing
"%python%" -I -B -u -X utf8 "%~dp0check_model.py" %*
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
:missing
echo Extract the entire diagnostics folder beside the Nova folder.
echo See the model check instructions in the README.
pause
exit /b 1
