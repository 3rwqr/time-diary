@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 停止时间日记

rem 平时不用这个。右键托盘图标 -> 退出 就行。
rem 只有在托盘图标被折叠、找不到的时候才双击这个。

set "PY="
rem ---- 便携版：压缩包里自带 Python，优先用它 ----
if exist "%~dp0python\python.exe" set "PY=%~dp0python\python.exe"
if not defined PY if exist "config\python.txt" (
    for /f "usebackq delims=" %%i in ("config\python.txt") do (
        if not defined PY if exist "%%~i" set "PY=%%~i"
    )
)
if not defined PY (
    for /f "delims=" %%i in ('where python 2^>nul') do (
        if not defined PY set "PY=%%i"
    )
)
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not defined PY if exist "C:\Python313\python.exe" set "PY=C:\Python313\python.exe"

if not defined PY (
    echo 没找到 Python，没法执行停止。
    pause
    exit /b 1
)

"!PY!" stop.py
echo.
pause
