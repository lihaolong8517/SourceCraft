@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
set "PY=C:\Users\Administrator\miniconda3\python.exe"
if not exist "%PY%" set "PY=python"
echo [diag] bat started %DATE% %TIME% > "%~dp0diag_bat_started.txt"
echo ==================================================
echo  yt-dlp dependency diagnostic (read-only, runs --version)
echo ==================================================
"%PY%" "%~dp0diag_dep.py"
echo.
echo python exit code = %ERRORLEVEL%
if exist "%~dp0diag_dep_result.txt" start "" notepad "%~dp0diag_dep_result.txt"
echo.
pause
