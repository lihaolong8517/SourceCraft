@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "OUT=%~dp0fix_low_label_result.txt"
> "%OUT%" echo === fix low integrity label (workspace sandbox tag) ===
>> "%OUT%" echo time: %DATE% %TIME%
>> "%OUT%" echo folder: %~dp0
>> "%OUT%" echo.
>> "%OUT%" echo --- BEFORE: yt-dlp.exe integrity label ---
icacls "%~dp0yt-dlp.exe" >> "%OUT%" 2>&1
>> "%OUT%" echo.
>> "%OUT%" echo --- applying (OI)(CI)Medium to the folder tree ---
icacls "%~dp0" /setintegritylevel "(OI)(CI)Medium" /T /C /Q >> "%OUT%" 2>&1
>> "%OUT%" echo setintegritylevel rc=%ERRORLEVEL%
>> "%OUT%" echo.
>> "%OUT%" echo --- AFTER: yt-dlp.exe integrity label ---
icacls "%~dp0yt-dlp.exe" >> "%OUT%" 2>&1
>> "%OUT%" echo.
>> "%OUT%" echo --- verify: yt-dlp.exe --version ---
"%~dp0yt-dlp.exe" --version >> "%OUT%" 2>&1
>> "%OUT%" echo yt-dlp.exe rc=%ERRORLEVEL%
>> "%OUT%" echo.
>> "%OUT%" echo If rc=0 the downloader can start again.
type "%OUT%"
echo.
echo Done. Log: fix_low_label_result.txt
pause
