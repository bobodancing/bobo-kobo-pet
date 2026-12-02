@echo off
setlocal
pushd "%~dp0" || exit /b 1

where py.exe >nul 2>&1
if errorlevel 1 goto python
py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 goto python
py -3 -X utf8 install_kobo.py %*
goto finish

:python
python -X utf8 install_kobo.py %*

:finish
set "KOBOPET_EXIT=%ERRORLEVEL%"
popd
pause
exit /b %KOBOPET_EXIT%
