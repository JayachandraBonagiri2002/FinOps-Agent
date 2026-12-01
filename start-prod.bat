@echo off
echo ============================================
echo   FinOps Agentic Copilot — PRODUCTION mode
echo   - no --reload (state survives file edits)
echo   - serves the built frontend from :8000
echo   - auto-restarts the backend if it crashes
echo ============================================
echo.

:: Build the frontend once so FastAPI can serve frontend/dist
cd /d %~dp0frontend
call npm run build
if errorlevel 1 (
    echo FRONTEND BUILD FAILED — fix the build before starting production mode.
    pause
    exit /b 1
)
cd /d %~dp0

if not exist logs mkdir logs

echo Backend starting on http://127.0.0.1:8000 (UI served from the same port)
echo Press Ctrl+C twice to stop.

:restart
python -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
echo.
echo [%date% %time%] Backend exited — restarting in 5 seconds... >> logs\restarts.log
timeout /t 5 /nobreak > nul
goto restart
