@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul && (py -3.11 -m venv .venv) || (python -m venv .venv)
  if errorlevel 1 goto :failed
)
".venv\Scripts\python.exe" -c "import fastapi, httpx, pydantic_settings, multipart, PIL, yaml, uvicorn, dotenv, tzdata" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -e .
  if errorlevel 1 goto :failed
)
if not exist "web\dist\index.html" (
  call npm.cmd --prefix web ci
  if errorlevel 1 goto :failed
  call npm.cmd --prefix web run build
  if errorlevel 1 goto :failed
)
echo Deck is opening at http://127.0.0.1:8000
rem Deck opens the browser after its local health endpoint responds.
".venv\Scripts\python.exe" -m deck --open
if errorlevel 1 goto :failed
exit /b 0
:failed
echo Deck could not start. Review the error above.
pause
exit /b 1
