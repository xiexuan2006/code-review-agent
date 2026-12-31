@echo off
chcp 65001 >nul
title Code Review Agent
cd /d %~dp0
echo 正在启动代码审查 Agent 图形界面...
echo 启动后浏览器将自动打开 http://127.0.0.1:7860
echo 关闭本窗口即可停止服务
echo.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" web\app.py
) else (
    echo [提示] 未找到 .venv 虚拟环境，使用系统 Python 启动。
    echo 建议先执行: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    python web\app.py
)
pause