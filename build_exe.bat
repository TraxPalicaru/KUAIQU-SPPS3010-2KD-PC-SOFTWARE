@echo off
setlocal
title KUAIQU PSU — Build EXE
color 0B
echo.
echo  ================================================
echo    KUAIQU DUAL PSU SPPS3010-2KD
echo    TrAx Electronic Brain 2026
echo    Build script — PyInstaller EXE
echo  ================================================
echo.

:: ── Check Python ──────────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found! Install from python.org
    pause & exit /b 1
)

:: ── Install / upgrade dependencies ────────────────────────────────
echo  [1/4] Installing dependencies...
pip install PyQt6 pyserial pyinstaller --upgrade --quiet
if errorlevel 1 (
    echo  [ERROR] pip install failed!
    pause & exit /b 1
)
echo       Done.
echo.

:: ── Clean previous build ──────────────────────────────────────────
echo  [2/4] Cleaning previous build...
if exist "dist\KUAIQU_PSU.exe"   del /f /q "dist\KUAIQU_PSU.exe"
if exist "build"                 rmdir /s /q "build"
if exist "KUAIQU_PSU.spec"       del /f /q "KUAIQU_PSU.spec"
echo       Done.
echo.

:: ── Build EXE ─────────────────────────────────────────────────────
echo  [3/4] Building EXE (this takes 1-2 minutes)...
echo.

pyinstaller ^
    --onefile ^
    --windowed ^
    --name "KUAIQU_PSU" ^
    --icon "app_icon.ico" ^
    --add-data "app_icon.ico;." ^
    --add-data "logo.ico;." ^
    --add-data "logo.png;." ^
    --add-data "protocol.py;." ^
    --hidden-import "serial" ^
    --hidden-import "serial.tools" ^
    --hidden-import "serial.tools.list_ports" ^
    --hidden-import "PyQt6.QtCore" ^
    --hidden-import "PyQt6.QtWidgets" ^
    --hidden-import "PyQt6.QtGui" ^
    --collect-all "PyQt6" ^
    --collect-all "serial" ^
    --noconfirm ^
    --clean ^
    main_app.py

if errorlevel 1 (
    echo.
    echo  [ERROR] Build FAILED! Check output above.
    pause & exit /b 1
)

:: ── Verify output ─────────────────────────────────────────────────
echo.
echo  [4/4] Verifying output...
if not exist "dist\KUAIQU_PSU.exe" (
    echo  [ERROR] EXE not found in dist\ folder!
    pause & exit /b 1
)

for %%A in ("dist\KUAIQU_PSU.exe") do set FILESIZE=%%~zA
set /a SIZEMB=%FILESIZE% / 1048576

echo.
echo  ================================================
echo    BUILD SUCCESSFUL!
echo    File:  dist\KUAIQU_PSU.exe
echo    Size:  ~%SIZEMB% MB
echo  ================================================
echo.
echo  Press any key to open the dist folder...
pause >nul
explorer dist
endlocal
