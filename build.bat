@echo off
REM ===================================================================
REM  One-click build. Produces dist\D2R_Twizted_Bot.exe (name set in d2r_bot.spec)
REM  Safe to run from anywhere: it switches to its own folder first.
REM ===================================================================
setlocal

REM %~dp0 is this script's own directory. Without this, running the file
REM from another working directory (or letting Windows double-nest the
REM extract) makes every relative path below point at the wrong place.
cd /d "%~dp0"
echo Working in: %CD%
echo.

if not exist "requirements.txt" (
    echo   ERROR: requirements.txt is not next to this script.
    echo.
    echo   This usually means the zip was extracted with an extra folder
    echo   level. Look for a nested d2r-sorc-bot\d2r-sorc-bot and run
    echo   build.bat from the INNER one, or move the inner folder's
    echo   contents up a level.
    echo.
    echo   Expected to find these here:
    echo     requirements.txt  main.py  bot\  gui\  tools\
    echo.
    dir /b
    pause
    exit /b 1
)

echo [1/5] Checking Python...
where py >nul 2>&1
if not errorlevel 1 (
    set "PY=py -3.12"
) else (
    where python >nul 2>&1
    if errorlevel 1 (
        echo   ERROR: no Python on PATH. Install Python 3.12 and tick
        echo   "Add python.exe to PATH" in the installer.
        pause
        exit /b 1
    )
    set "PY=python"
)
%PY% --version
if errorlevel 1 (
    echo   ERROR: Python 3.12 not available. Trying plain 'python'...
    set "PY=python"
    %PY% --version || (pause & exit /b 1)
)

echo.
echo [2/5] Creating virtual environment (.venv)...
if not exist ".venv\Scripts\activate.bat" (
    %PY% -m venv .venv
    if errorlevel 1 (
        echo   ERROR: could not create the virtual environment.
        pause
        exit /b 1
    )
)
call ".venv\Scripts\activate.bat"

echo.
echo [3/5] Installing dependencies...
python -m pip install --upgrade pip >nul 2>&1
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo   ERROR: dependency install failed. If it was a network timeout,
    echo   just run build.bat again.
    pause
    exit /b 1
)

echo.
echo [4/5] Running self-check...
python main.py --check

echo.
echo [5/5] Building the executable...
pyinstaller d2r_bot.spec --noconfirm --clean
if errorlevel 1 (
    echo   ERROR: PyInstaller failed.
    pause
    exit /b 1
)

echo.
echo Copying runtime folders next to the exe...
if not exist "dist\templates" mkdir "dist\templates"
if not exist "dist\profiles" mkdir "dist\profiles"
REM NEVER overwrite what is already in dist: that is YOUR calibration, your
REM captured templates and your pickit edits. robocopy /XC /XN /XO copies only
REM files that do not exist there yet. (The old xcopy /Y silently replaced
REM dist\profiles\default.json -- your globe calibration -- on every rebuild.)
if exist "templates\*" robocopy templates dist\templates /E /XC /XN /XO /NFL /NDL /NJH /NJS >nul
if exist "profiles\*"  robocopy profiles  dist\profiles  /E /XC /XN /XO /NFL /NDL /NJH /NJS >nul
if exist "pickit.nip" if not exist "dist\pickit.nip" copy pickit.nip dist\ >nul
if not exist "dist\tools" mkdir "dist\tools"
if exist "tools\*" xcopy /E /I /Y tools dist\tools >nul

echo.
echo ===================================================================
echo  DONE.  dist\D2R_Twizted_Bot.exe
echo.
echo  Right-click it and choose "Run as administrator" -- without that
echo  D2R ignores the input and the hotkeys will not register.
echo  Dry run is ON by default. Leave it on until you have read the log.
echo ===================================================================
pause
