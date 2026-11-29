@echo off
rem MidiCompanion exe build - PyInstaller onedir+windowed, verified 2026-11-30.
rem Cold build ~43s (cached ~3s). Output: dist\companion\companion.exe (~103 MB total).
rem Requires: python 3.14 in PATH, pyinstaller>=6.x, PySide6, icon assets\companion.ico.
rem NOTE: command kept on ONE line - caret continuation breaks under LF endings.
rem NOTE: ROOT must NOT end with a backslash inside quotes: "%ROOT%\" -> \" escapes
rem the closing quote and swallows the following arguments (measured:
rem "pyinstaller: error: the following arguments are required: scriptname").
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "ICON=%ROOT%\assets\companion.ico"
set "LOG=%ROOT%\build\pyinstaller_log.txt"

if not exist "%ICON%" (
    echo [build_exe] missing icon: %ICON%
    exit /b 1
)
if not exist "%ROOT%\build" mkdir "%ROOT%\build"

python -m PyInstaller --noconfirm --onedir --windowed --name companion --icon "%ICON%" --specpath "%ROOT%" --workpath "%ROOT%\build\pyinstaller" --distpath "%ROOT%\dist" "%ROOT%\companion.py" > "%LOG%" 2>&1

if errorlevel 1 (
    echo [build_exe] FAILED - see %LOG%
    exit /b 1
)
if not exist "%ROOT%\dist\companion\companion.exe" (
    echo [build_exe] exe missing after build - see %LOG%
    exit /b 1
)
rem Runtime window icon: the frozen exe looks for assets\companion.ico next to
rem itself (app.py _find_icon). Copy it into the dist so moving dist\ keeps the
rem window icon working (the exe-resource icon from --icon always works anyway).
if not exist "%ROOT%\dist\companion\assets" mkdir "%ROOT%\dist\companion\assets"
copy /y "%ICON%" "%ROOT%\dist\companion\assets\companion.ico" >nul
echo [build_exe] OK: %ROOT%\dist\companion\companion.exe
echo [build_exe] log: %LOG%
endlocal
