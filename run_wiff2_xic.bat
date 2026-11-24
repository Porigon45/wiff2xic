@echo off
setlocal

if "%~1"=="" (
  echo Drag a folder containing WIFF2 files onto this BAT file.
  echo.
  echo Or run:
  echo   run_wiff2_xic.bat "C:\path\to\folder"
  pause
  exit /b 2
)

py "%~dp0wiff2_xic.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if not "%EXIT_CODE%"=="0" echo Processing ended with an error. See the messages above.
pause
exit /b %EXIT_CODE%
