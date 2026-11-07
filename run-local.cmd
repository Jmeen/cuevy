@echo off
rem Cuevy on this PC only (http://localhost:8790), for trying it before the server is up.
rem Open it in Chrome or Edge: localhost may use the microphone. Sign in with the token
rem local-dev-token. Data stays in data\local; the Gemini key comes from .env.
cd /d "%~dp0"
set CUEVY_DATA=%~dp0data\local
set CUEVY_DEV_TOKENS=local-dev-token=me
start "" cmd /c "timeout /t 4 >nul & start http://localhost:8790/"
.venv\Scripts\python.exe -m uvicorn server.app:app --host 127.0.0.1 --port 8790
pause
