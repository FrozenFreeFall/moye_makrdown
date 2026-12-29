@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title Markleaf - Windows + Linux

echo 请选择要打包的平台
echo   [1] 仅 Windows x64（EXE 和 ZIP）
echo   [2] 仅 Linux x64（tar.gz）
echo   [3] Windows x64 和 Linux x64
echo.
echo 按数字键选择，5 秒后自动打包两个平台。
"%SystemRoot%\System32\choice.exe" /C 123 /N /T 5 /D 3
set "target=%errorlevel%"
if "%target%"=="2" goto linux
if not "%target%"=="1" if not "%target%"=="3" goto failed

if not exist "%~dp0build.ps1" (
    echo 找不到 build.ps1，请将打包脚本放在 Markleaf 项目根目录。
    goto failed
)

echo 正在打包 Windows x64，请等待依赖检查、自动化测试、EXE 构建和自检完成。
echo 如果原程序正在运行，新版将生成在 build\portable\Markleaf 目录。
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0build.ps1"
if not "%errorlevel%"=="0" goto failed

echo.
echo Windows 打包成功。请在上方列出的目录中运行 Markleaf.exe。
echo 分发时请使用 dist\Markleaf-Windows-x64.zip，解压后保留整个 Markleaf 文件夹。
if "%target%"=="1" goto done

:linux
echo.
echo 正在打包 Linux x64，需要 Python 3.12 或更高版本和 pip，获取依赖时需要联网。
if not exist "%~dp0tools\build_linux.py" (
    echo 找不到 tools\build_linux.py，请检查项目文件是否完整。
    goto linux_failed
)
set "python=%~dp0.venv\Scripts\python.exe"
if not exist "%python%" set "python=python"
"%python%" -X utf8 "%~dp0tools\build_linux.py"
if not "%errorlevel%"=="0" goto linux_failed
echo Linux 打包成功。分发包为 dist\Markleaf-Linux-x64.tar.gz。
echo 请在 Linux 上解压，运行 ./Markleaf/Markleaf 启动程序。

:done
echo.
echo 所选平台已全部打包完成。
pause
exit /b 0

:linux_failed
if "%target%"=="3" echo Windows 包已生成，重新双击脚本后按 2 可单独重试 Linux 打包。
echo Linux 打包失败，请检查 Python 版本、依赖下载和上方错误信息。
pause
exit /b 1

:failed
echo.
echo 打包失败，请查看上方错误信息。
pause
exit /b 1
