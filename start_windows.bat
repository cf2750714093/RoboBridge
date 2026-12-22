@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [RoboBridge] 首次启动，正在创建 Python 虚拟环境并安装核心依赖...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
echo [RoboBridge] 正在启动原生轻量桌面客户端与 MCP/OpenAPI 双协议网关...
.venv\Scripts\python.exe -m robobridge %*
