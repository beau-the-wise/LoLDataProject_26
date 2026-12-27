@echo off
rem Double-click to open League Lab. It uses the project's own Python, with no terminal window.
cd /d "%~dp0"
set "PY=.venv\Scripts\pythonw.exe"
if not exist "%PY%" set "PY=pythonw"
start "" "%PY%" -m lol_roles.app
