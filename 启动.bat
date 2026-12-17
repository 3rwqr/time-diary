@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 时间日记

rem ============================================================
rem  双击这个文件 = 在后台开始记录。
rem  不会留下黑窗口，右下角托盘会出现一个钟表图标。
rem
rem  想停止：右键托盘图标 -> 退出
rem  想看记录：左键点托盘图标（或右键 -> 打开界面）
rem
rem  找 Python 的顺序（前一个不行才试后一个）：
rem    0. 同目录下 python\python.exe —— 便携版压缩包自带的那份
rem    1. config\python.txt 里写的路径（你手动指定的）
rem    2. 环境变量 PATH
rem    3. 常见安装目录
rem  要换 Python，只改 config\python.txt 一行字。
rem ============================================================

set "PY="

rem ---- 便携版：压缩包里自带 Python，优先用它（装了 Python 的机器也能用） ----
if exist "%~dp0python\python.exe" call :try "%~dp0python\python.exe"

if not defined PY if exist "config\python.txt" (
    for /f "usebackq delims=" %%i in ("config\python.txt") do (
        if not defined PY call :try "%%~i"
    )
)

if not defined PY (
    for /f "delims=" %%i in ('where python 2^>nul') do (
        if not defined PY call :try "%%i"
    )
)

if not defined PY call :try "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined PY call :try "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY call :try "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not defined PY call :try "C:\Python313\python.exe"
if not defined PY call :try "C:\Python312\python.exe"
if not defined PY call :try "C:\Program Files\Python313\python.exe"

if not defined PY (
    echo.
    echo   没找到能用的 Python。
    echo.
    echo   办法：把 python.exe 的完整路径写进下面这个文件，一行就够：
    echo       %~dp0config\python.txt
    echo.
    echo   比如：  C:\Python313\python.exe
    echo.
    pause
    exit /b 1
)

rem ---- 优先用同目录的 pythonw.exe：它不带控制台窗口 ----
for %%d in ("!PY!") do set "PYDIR=%%~dpd"
set "PYW=!PYDIR!pythonw.exe"
if not exist "!PYW!" set "PYW=!PY!"

rem ---- start 之后本窗口立刻关掉，不在桌面上留东西 ----
start "" "!PYW!" "%~dp0tray.py"
exit /b 0


rem ============================================================
rem  子程序：验证候选的 python 能不能真跑起来，能就记下
rem ============================================================
:try
if defined PY goto :eof
if not exist "%~1" goto :eof
echo %~1 | findstr /i "WindowsApps" >nul
if not errorlevel 1 goto :eof
"%~1" -c "import sys" >nul 2>&1
if errorlevel 1 goto :eof
set "PY=%~1"
goto :eof
