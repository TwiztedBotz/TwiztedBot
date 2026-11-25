@echo off
REM Run the bot from SOURCE with the exe's data (dist\: profiles, progress,
REM learned files, logs). An edit to the code takes effect the next time the
REM bot is started -- no build.bat. tuning.json in dist\ changes numbers while
REM it runs. Asks for administrator rights like the exe (D2R ignores input
REM from a non-elevated program).
setlocal
set "HERE=%~dp0"
if not exist "%HERE%dist" (
    echo dist\ not found next to this file -- run build.bat once first.
    pause
    exit /b 1
)
cd /d "%HERE%dist"
echo Running from source: %HERE%main.py
echo Data folder        : %CD%
"%HERE%.venv\Scripts\python.exe" "%HERE%main.py" %*
if errorlevel 1 pause
