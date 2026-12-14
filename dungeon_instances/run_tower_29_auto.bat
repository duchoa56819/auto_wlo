@echo off
chcp 65001 >nul
title WLO
color 0B

echo =====================================================================
echo        WLO AUTO THAP 29 TANG (SKY TOWER) - LIVE FRIDA CONTROLLER
echo =====================================================================
echo [*] Dang khoi chay giao dien do hoa...
echo.

python -u "%~dp0wlo_tower_29_auto_gui.py"

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Ung dung da dong hoac gap loi.
    pause
)
