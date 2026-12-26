@echo off
rem Sets up the detection engine in its own Python environment.
setlocal
set "TARGET=%LOCALAPPDATA%\PointCloudToRevit\venv"
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>nul
if errorlevel 1 (
  echo Install 64-bit Python 3.10 or later from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
py -3 -m venv "%TARGET%" || goto failed
"%TARGET%\Scripts\python.exe" -m pip install -r "%~dp0PointCloudToRevit.extension\engine\requirements.txt" || goto failed
echo.
echo The detection engine is ready.
pause
exit /b 0
:failed
echo.
echo Setup failed. The message above says why.
pause
exit /b 1
