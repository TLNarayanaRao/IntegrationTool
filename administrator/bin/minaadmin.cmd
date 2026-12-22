@echo off
setlocal
rem Manual start/stop for an extracted MINA Control Plane. For a service that starts
rem at boot with HTTPS and generated keys, run scripts\control-plane-setup.ps1 instead.
set "ADMIN_EXE=%~dp0..\MinaAdministrator.exe"
if not defined MINA_ADMIN_PID_DIR set "MINA_ADMIN_PID_DIR=%LOCALAPPDATA%\MINA\ControlPlane"
set "PID_FILE=%MINA_ADMIN_PID_DIR%\minaadmin.pid"
set "ADMIN_PORT=%MINA_ADMIN_PORT%"
if not defined ADMIN_PORT set "ADMIN_PORT=9080"
set "ADMIN_SCHEME=http"
if defined MINA_ADMIN_SSL_CERTFILE set "ADMIN_SCHEME=https"
if /I "%~1"=="start" goto start
if /I "%~1"=="stop" goto stop
if /I "%~1"=="run" goto run
if /I "%~1"=="status" goto status
echo Usage: minaadmin.cmd start^|stop^|run^|status
echo   Uses MINA_ADMIN_PORT (default 9080), MINA_ADMIN_SSL_CERTFILE/KEYFILE for HTTPS,
echo   MINA_ADMIN_DATA_DIR and MINA_ADMIN_PID_DIR (default %%LOCALAPPDATA%%\MINA\ControlPlane).
exit /b 2

:start
if not exist "%MINA_ADMIN_PID_DIR%" mkdir "%MINA_ADMIN_PID_DIR%"
powershell -NoProfile -Command "$f=$env:PID_FILE; if((Test-Path -LiteralPath $f) -and (Get-Process -Id (Get-Content -LiteralPath $f) -ErrorAction SilentlyContinue)){Write-Host 'MINA Control Plane is already running'; exit 0}; $p=Start-Process -FilePath $env:ADMIN_EXE -WindowStyle Hidden -PassThru; Set-Content -LiteralPath $f -Value $p.Id; Write-Host ('MINA Control Plane started (PID ' + $p.Id + ') on ' + $env:ADMIN_SCHEME + '://127.0.0.1:' + $env:ADMIN_PORT + '/')"
exit /b %ERRORLEVEL%

:run
"%ADMIN_EXE%"
exit /b %ERRORLEVEL%

:stop
powershell -NoProfile -Command "$f=$env:PID_FILE; if(Test-Path -LiteralPath $f){$adminPid=Get-Content -LiteralPath $f; Stop-Process -Id $adminPid -ErrorAction SilentlyContinue; Remove-Item -LiteralPath $f -Force; Write-Host 'MINA Control Plane stopped'} else {Write-Host 'MINA Control Plane is not running (no PID file)'}"
exit /b %ERRORLEVEL%

:status
schtasks /Query /TN "MINA Control Plane" >nul 2>&1 && (echo Scheduled task "MINA Control Plane" is installed: & schtasks /Query /TN "MINA Control Plane" /FO LIST | findstr /B /C:"Status")
rem Health only (no credentials are sent); -k because a self-signed certificate is not in the Windows trust store.
curl.exe -s -k --max-time 5 %ADMIN_SCHEME%://127.0.0.1:%ADMIN_PORT%/api/health
echo.
exit /b 0
