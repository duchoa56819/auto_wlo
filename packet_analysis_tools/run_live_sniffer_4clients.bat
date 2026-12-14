@echo off
setlocal
chcp 65001 > nul
title WLO Live Packet Sniffer - 4 Clients (alogin*.exe)
color 0A

set "SCRIPT_DIR=%~dp0"
set "SNIFFER_PY=%SCRIPT_DIR%wlo_live_sniffer.py"
set "LOG_FILE=%SCRIPT_DIR%live_packet_log.txt"

cd /d "%SCRIPT_DIR%"
cls

echo ==============================================================================
echo       WLO LIVE PACKET SNIFFER ^& TRANSLATOR (CA 4 CLIENT ALOGIN)
echo ==============================================================================
echo [*] Dang lang nghe dong thoi tat ca tien trinh alogin*.exe dang mo...
echo [*] Du lieu goi tin se duoc boc tach truc tiep tren man hinh va luu vao:
echo     %LOG_FILE%
echo ==============================================================================
echo.

where python > nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [!] Khong tim thay Python trong PATH. Vui long cai dat Python truoc!
    echo.
    pause
    exit /b 1
)

if not exist "%SNIFFER_PY%" (
    echo [!] Khong tim thay file: "%SNIFFER_PY%"
    echo.
    pause
    exit /b 1
)

python -u "%SNIFFER_PY%" --all --no-ping --save "%LOG_FILE%" %*
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if %EXIT_CODE% NEQ 0 (
    echo [!] Da dung lai hoac xay ra loi ^(Ma loi: %EXIT_CODE%^).
) else (
    echo [*] Da ket thuc phien lang nghe goi tin.
)
echo ==============================================================================
pause
endlocal & exit /b %EXIT_CODE%
