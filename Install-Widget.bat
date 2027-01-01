@echo off
cd /d "%~dp0"
py -3 -m pip install -r requirements.txt || goto fail
py -3 install_shortcuts.py || goto fail
echo Done.
pause
exit /b 0
:fail
echo Failed. Install Python 3.10+ from python.org and try again.
pause
