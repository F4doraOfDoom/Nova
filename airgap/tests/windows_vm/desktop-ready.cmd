@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Optional one-line readiness beacon for the disposable NOVA-LAB account.
rem Copy manually to that test account's Startup folder before sealing.
if /i not "%COMPUTERNAME%"=="NOVA-LAB" exit /b 10
if /i not "%USERNAME%"=="NovaQA" exit /b 11
set "PATH=%SystemRoot%\System32;%SystemRoot%"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; if ((Get-ItemProperty 'HKLM:\HARDWARE\DESCRIPTION\System\BIOS').SystemManufacturer -ne 'QEMU' -or [Environment]::Is64BitOperatingSystem -ne $true -or (Get-WinSystemLocale).Name -ne 'en-US' -or (Get-WinUserLanguageList)[0].InputMethodTips[0] -ne '0409:00000409') {exit 12}; $sid = (Get-Process -Id $PID).SessionId; if ($sid -eq 0) { exit 13 }; for ($i=0; $i -lt 90; $i++) { $procs=Get-Process | Where-Object SessionId -eq $sid; if ($procs.Name -contains 'explorer' -and $procs.Name -notcontains 'LogonUI' -and $procs.Name -notcontains 'Nova') {exit 0}; Start-Sleep -Seconds 1 }; exit 14"
if errorlevel 1 exit /b 15
mode COM1: baud=115200 parity=N data=8 stop=1 >NUL || exit /b 16
echo NOVA_DESKTOP_READY>COM1
exit /b 0
