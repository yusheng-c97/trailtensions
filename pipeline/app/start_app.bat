@echo off
rem TrailTensions: starts the queue worker and the web app, then opens the app in your browser.
rem Online use: setup_online.bat (once) makes Tailscale Funnel forward https://<this-pc>.ts.net to this app.
cd /d "%~dp0"
py -3.13 -m pip install fastapi uvicorn --quiet
py -3.13 -X utf8 auth.py list | findstr /r "." >nul || (
  echo.
  echo No accounts yet. Make yours first, for example:
  echo   py -3.13 -X utf8 auth.py add admin --name "Admin" --admin
  echo.
  pause
  exit /b
)
start "TrailTensions queue" cmd /k py -3.13 -X utf8 pipeline.py run --watch
start "TrailTensions app" cmd /k py -3.13 -X utf8 server.py
where tailscale >nul 2>nul && tailscale funnel status
timeout /t 4 /nobreak >nul
start "" http://127.0.0.1:8765
