@echo off
rem Opens the Library Cleaner. Nothing is moved or deleted until you tick it and confirm.
setlocal
cd /d "%~dp0"
set "PYW="
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-3*" "%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do if not defined PYW call :try "%%~D"
if defined PYW (
  start "" "%PYW%" cleaner.pyw
  exit /b
)
set "PY="
for %%P in ("py -3" "python") do if not defined PY (
  %%~P cleaner.pyw --check >nul 2>&1 && set "PY=%%~P"
)
if not defined PY (
  echo Python 3 with tkinter was not found. Get it from https://www.python.org/downloads/ and try again.
  pause
  exit /b
)
start "" /min %PY% cleaner.pyw
exit /b

:try
if not exist "%~1\pythonw.exe" exit /b
"%~1\python.exe" cleaner.pyw --check >"%TEMP%\lc_check.txt" 2>&1
if errorlevel 1 exit /b
findstr /c:"Could not find" "%TEMP%\lc_check.txt" >nul && exit /b
set "PYW=%~1\pythonw.exe"
exit /b
