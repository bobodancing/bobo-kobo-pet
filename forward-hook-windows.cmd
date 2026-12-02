@echo off
setlocal
if not "%~1"=="" set "KCP_EVENTS_PORT=%~1"
set "KCP_AGENT_SOURCE=%~2"

where py.exe >nul 2>&1
if errorlevel 1 goto try_python
py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto launcher

:try_python
python -X utf8 "%~dp0hook.py"
exit /b %ERRORLEVEL%

:launcher
py -3 -X utf8 "%~dp0hook.py"
exit /b %ERRORLEVEL%
