@echo off
chcp 65001 >nul
title MineLight 启动器
cd /d "%~dp0"

if exist "%~dp0MineLight.exe" (
    start "" "%~dp0MineLight.exe"
    exit /b
)

for %%P in (pythonw.exe python.exe) do (
    where %%P >nul 2>nul && (
        start "" %%P "%~dp0launcher.py"
        exit /b
    )
)

echo 没有找到 Python，也没有 MineLight.exe。
echo 请先运行 build_exe.ps1 打包，或安装 Python 3.10+ 后再双击本脚本。
pause