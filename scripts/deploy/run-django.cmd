@echo off
rem Serve the live backend: waitress on loopback, output appended to the log. Called by run-django.ps1.
rem   %1 = live folder, %2 = port, %3 = log file
cd /d "%~1\backend"
set DJANGO_SETTINGS_MODULE=config.settings.dev
set PYTHONUNBUFFERED=1
"%~1\backend\.venv\Scripts\waitress-serve.exe" --listen=127.0.0.1:%2 --threads=12 config.wsgi:application >> "%~3" 2>&1
