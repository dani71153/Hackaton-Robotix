@echo off
setlocal
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
if errorlevel 1 goto use_python
py -3 "%~dp0scripts\bootstrap.py" %*
exit /b %errorlevel%

:use_python
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
if errorlevel 1 goto missing_python
python "%~dp0scripts\bootstrap.py" %*
exit /b %errorlevel%

:missing_python
echo Python 3.11 or newer is required.
exit /b 1
