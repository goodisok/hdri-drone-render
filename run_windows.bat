@echo off
title HDRI Drone Render Platform
cd /d "%~dp0"

echo ========================================
echo   HDRI Drone Render Platform
echo   无人机检测合成数据集生成平台
echo ========================================
echo.

REM Check Python
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH!
    echo Please install Python 3.10+ from https://www.python.org/downloads/
    pause
    exit /b 1
)

echo [1/3] Installing Python dependencies...
cd backend
pip install -r ..\requirements.txt -q
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)
echo   Done!

echo [2/3] Starting platform server...
echo   Open http://localhost:8000 in your browser
echo   Press Ctrl+C to stop
echo.

python main.py
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Server exited with error.
    pause
)
