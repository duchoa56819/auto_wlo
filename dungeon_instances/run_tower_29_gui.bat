@echo off
chcp 65001 >nul
title WLO Sky Tower 29 - Simulator & Auto Controller
color 0B

echo =====================================================================
echo         WLO SKY TOWER (THÁP 29 TẦNG) - SIMULATOR & CONTROLLER
echo =====================================================================
echo [*] Dang khoi chay giao dien do hoa mo phong Thap 29 Tang...
echo.

python -u "%~dp0wlo_tower_29_gui.py" --gui

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [!] Ung dung da dong hoac gap loi.
    pause
)
