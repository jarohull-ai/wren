@echo off
rem One-click installer for Wren (Noor's Helper AI).
rem Double-click this file. It checks Python, sets Wren up in its own
rem private folder, proves Wren works, and writes run-wren.bat for you.
rem The brain installs itself: the runner during install, the starter
rem model downloading in the background afterwards. Other big downloads
rem still ASK first. Nothing else is forced.
rem If Python is not on this computer at all, this file offers to get
rem Python 3.12 for you (winget first, else the python.org installer),
rem then carries on with the install. Nothing downloads unless you say yes.
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py install.py %*
  goto :done
)
where python >nul 2>nul
if not errorlevel 1 (
  python install.py %*
  goto :done
)
rem --- No Python at all: say so plainly, then offer to fetch it. ---
echo Python is not installed on this computer, so Wren cannot be set up yet.
echo Wren needs Python 3.12 to run.
echo.
set "_getpy="
set /p _getpy="Do you want me to get Python for you? (Y/N) "
if /i "%_getpy%"=="Y" goto :getpython
if /i "%_getpy%"=="YES" goto :getpython
echo No problem. Get Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then double-click this file again.
echo.
pause
exit /b 1

:getpython
echo Getting Python 3.12 for you - this downloads it from the internet and takes a few minutes. Please wait.
where winget >nul 2>nul
if %errorlevel%==0 (
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  if not errorlevel 1 goto :trypython
  echo That download did not work, so I will try the Python website instead.
) else (
  echo winget is not on this computer, so I will try the Python website instead.
)
powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile '%TEMP%\python-3.12.10-amd64.exe'"
if not exist "%TEMP%\python-3.12.10-amd64.exe" goto :fetchfailed
echo Installing Python 3.12 - this takes a few minutes. Please wait.
"%TEMP%\python-3.12.10-amd64.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1
if errorlevel 1 goto :fetchfailed

:trypython
rem The Python installer updates PATH for new windows, not this one,
rem so try the usual install folders first, then py / python.
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" install.py %*
  goto :done
)
if exist "%ProgramFiles%\Python312\python.exe" (
  "%ProgramFiles%\Python312\python.exe" install.py %*
  goto :done
)
where py >nul 2>nul
if %errorlevel%==0 (
  py install.py %*
  goto :done
)
where python >nul 2>nul
if not errorlevel 1 (
  python install.py %*
  goto :done
)
echo Python is installed now, but this window cannot see it yet.
echo Close this window and double-click install-wren.bat again - it will carry on from there.
echo.
pause
exit /b 1

:fetchfailed
echo I could not get Python for you automatically.
echo Get Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then double-click this file again.
echo.
pause
exit /b 1

:done
echo.
pause
