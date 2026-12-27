@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install -r requirements-dev.txt || goto failed
"%PY%" -X utf8 -m app.seed || goto failed
"%PY%" -X utf8 tools\serve.py start || goto failed
echo 本地启动后请访问 http://127.0.0.1:8166/
echo 仅在本机查看 data\accounts.txt 获取演示账号，切勿上传。
popd
pause
exit /b 0
:failed
echo 安装未完成，请检查 Python 3.11 和网络。
popd
pause
exit /b 1
