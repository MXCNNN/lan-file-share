@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo [错误] 未检测到 Python，请先安装 Python 3.9+ 并勾选 Add python.exe to PATH。
  pause
  exit /b 1
)

call :ensure_firewall

echo 正在启动局域网文件传输站（监听 0.0.0.0:8000）...
python app.py --open
pause
exit /b 0

:ensure_firewall
netsh advfirewall firewall show rule name="Lan File Share 8000" >nul 2>&1
if not errorlevel 1 exit /b 0
net session >nul 2>&1
if not errorlevel 1 (
  netsh advfirewall firewall add rule name="Lan File Share 8000" dir=in action=allow protocol=TCP localport=8000 >nul
  if not errorlevel 1 echo [信息] 已自动添加 Windows 防火墙入站规则（TCP 8000）。
  exit /b 0
)
echo [提示] 若其他电脑无法访问，请右键本脚本选择“以管理员身份运行”一次，或手动放行 TCP 8000。
exit /b 0
