@echo off
rem Double-click any time: safe backup of the bot's data. Works on both PCs (office E: / home F:):
rem it uses its own folder to find the project.
rem   - every SQLite database in data\ (trading.db, research.db, any other) via SQLite's online
rem     backup API: a correct copy even while the bot is running
rem   - the research reports in logs\research\
rem   - checks every copy with PRAGMA integrity_check and prints OK / FAILED
rem   - compresses it all into one zip: %USERPROFILE%\Documents\nifty-backup\YYYY-MM-DD_HHMM.zip
rem Stops and copies nothing if the free disk space is less than 2x the expected backup size.
rem Keeps the newest 3 backups and deletes older ones, only inside that nifty-backup folder.
rem Never copies .env, tokens or secrets.
rem Changes nothing in the bot, makes no Upstox call. The work is done by scripts\backup_data.py
rem (standard library only).
setlocal EnableExtensions
cd /d "%~dp0.." || (echo Could not open the project folder "%~dp0..". & pause & exit /b 1)
title NIFTY - data backup

rem Which Python: the office environment, else the project's .venv, else python on PATH.
rem Each one is test-started first (a .venv copied from the other PC exists but does not start).
set "OFFICE_PY=C:\Users\Prince\venvs\nifty-bot\Scripts\python.exe"
set "HOME_PY=%CD%\.venv\Scripts\python.exe"
set "PY="
if exist "%OFFICE_PY%" call :try_python "%OFFICE_PY%"
if not defined PY if exist "%HOME_PY%" call :try_python "%HOME_PY%"
if not defined PY call :try_python python
if not defined PY (
  echo STOPPED: no working Python found. Tried:
  echo   office PC: %OFFICE_PY%
  echo   home PC:   %HOME_PY%
  echo   python on PATH
  echo Nothing was copied.
  echo.
  echo Backup finished - press any key
  pause >nul
  exit /b 1
)

echo === NIFTY data backup ===
"%PY%" "%~dp0backup_data.py" --project "%CD%"
set "RC=%ERRORLEVEL%"
echo.
echo Backup finished - press any key
pause >nul
exit /b %RC%

rem ---------------------------------------------------------------------------
rem :try_python <python> sets PY only if that Python starts and has sqlite3.
:try_python
"%~1" -c "import sqlite3, sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%~1"
exit /b 0
