@echo off
chcp 65001 >nul
title WLO Sky Tower 29 - Simulator & Auto Controller
color 0B

echo =====================================================================
echo         WLO SKY TOWER (THÁP 29 TẦNG) - SIMULATOR & CONTROLLER
echo =====================================================================
echo.
echo Chon che do khoi chay:
echo   [1] Giao dien do hoa truc quan (GUI Tkinter - Khuyen nghi)
echo   [2] Mo phong Dry-Run sieu toc (Console 5.0x Speed)
echo   [3] Mo phong Dry-Run chay tung buoc (--step)
echo   [4] Chay thuc te ket noi Frida toi 4 Client alogin (--live)
echo   [0] Thoat
echo =====================================================================
echo.

set /p opt="Nhap lua chon cua ban [0-4] (Mac dinh 1): "
if "%opt%"=="" set opt=1
if "%opt%"=="1" goto opt1
if "%opt%"=="2" goto opt2
if "%opt%"=="3" goto opt3
if "%opt%"=="4" goto opt4
if "%opt%"=="0" exit /b

:opt1
cls
python -u "%~dp0dungeon_instances\wlo_tower_29_gui.py" --gui
goto end

:opt2
cls
python -u "%~dp0dungeon_instances\wlo_tower_29_gui.py" --dry-run --speed 5.0
goto end

:opt3
cls
python -u "%~dp0dungeon_instances\wlo_tower_29_gui.py" --dry-run --step
goto end

:opt4
cls
python -u "%~dp0dungeon_instances\wlo_tower_29_gui.py" --live
goto end

:end
echo.
pause
