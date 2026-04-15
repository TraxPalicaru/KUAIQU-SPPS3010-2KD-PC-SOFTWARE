@echo off
title KUAIQU PSU — Install Dependencies
color 0B
echo.
echo  ================================================
echo    KUAIQU DUAL PSU — Dependency Installer
echo  ================================================
echo.
echo  Installing: PyQt6, pyserial, pyinstaller
echo.
pip install PyQt6 pyserial pyinstaller --upgrade
echo.
echo  ================================================
echo  Done! Run the program with:
echo    python main_app.py
echo  ================================================
echo.
pause
