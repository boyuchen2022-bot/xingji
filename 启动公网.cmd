@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -B -X utf8 tools\serve.py start --public
set "RESULT=%ERRORLEVEL%"
popd
pause
exit /b %RESULT%
