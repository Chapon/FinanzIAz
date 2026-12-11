@echo off
setlocal
cd /d "D:\Rodrigo\FinanzIAs\FinanzIAs"

rem Con el Python del .venv del repo, como abrir_app.bat (tarea 499): hasta el 2026-12-11, sin el
rem .venv caia a "python", el primero del PATH (la Anaconda o el stub de WindowsApps).
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" goto sin_venv

echo Generando snapshot fresco desde finanzias.db ...
"%PY%" scripts\refresh_dashboard.py
if errorlevel 1 (
  echo.
  echo *** FALLO al refrescar el dashboard ***
  pause
  exit /b 1
)
echo.
echo Listo. Reabri el artifact del dashboard.
pause
exit /b 0

:sin_venv
echo *** No esta el .venv del repo: %CD%\.venv ***
echo Crealo con: python -m venv .venv  y despues  .venv\Scripts\pip install -r requirements.lock
pause
exit /b 1
