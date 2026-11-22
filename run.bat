@echo off
REM Run from source without building an exe. Same folder-safety as build.bat.
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"
echo Working in: %CD%
echo.
if "%~1"=="" (
    python main.py
) else (
    python %*
)
pause
