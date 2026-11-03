@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 设置文件保存路径
echo.
echo   设置三个文件夹的位置：
echo     1. 登记表（源文件）放哪
echo     2. 每天出的三份表放哪
echo     3. 每周归档的成品放哪
echo.
echo   只影响本机，不会上传到 GitHub。
echo.
pause
python tools\setup_paths.py
echo.
pause
