@echo off
setlocal
pushd "%~dp0" || exit /b 1

where py.exe >nul 2>&1
if errorlevel 1 goto try_python
py -3 -c "import sys; from PIL import Image, ImageDraw; raise SystemExit(sys.version_info < (3, 9) or not hasattr(Image, 'Resampling'))" >nul 2>&1
if not errorlevel 1 goto run_py
where python.exe >nul 2>&1
if errorlevel 1 goto check_py
python -c "import sys; from PIL import Image, ImageDraw; raise SystemExit(sys.version_info < (3, 9) or not hasattr(Image, 'Resampling'))" >nul 2>&1
if not errorlevel 1 goto run_python

:check_py
py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 goto try_python

:run_py
if "%~1"=="" goto gui_py
py -3 -X utf8 start_windows.py %*
goto finish

:try_python
where python.exe >nul 2>&1
if errorlevel 1 goto missing
python -c "import sys; raise SystemExit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 goto missing

:run_python
if "%~1"=="" goto gui_python
python -X utf8 start_windows.py %*
goto finish

:gui_py
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)"') do call :open_gui "%%P"
goto gui_finish

:gui_python
for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)"') do call :open_gui "%%P"
goto gui_finish

:open_gui
if exist "%~dp1pythonw.exe" (
    start "" "%~dp1pythonw.exe" -X utf8 "%~dp0start_windows.py"
) else (
    start "" "%~1" -X utf8 "%~dp0start_windows.py"
)
exit /b %ERRORLEVEL%

:gui_finish
set "KOBOPET_EXIT=%ERRORLEVEL%"
popd
exit /b %KOBOPET_EXIT%

:missing
echo Install Python 3.9 or newer from https://www.python.org/downloads/windows/
echo Enable the Python launcher or add Python to PATH during setup.
popd
pause
exit /b 1

:finish
set "KOBOPET_EXIT=%ERRORLEVEL%"
popd
pause
exit /b %KOBOPET_EXIT%
