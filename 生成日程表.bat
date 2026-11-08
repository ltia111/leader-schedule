@echo off
chcp 65001 >nul
title 南京分行班子成员日程表 - 生成器
cd /d "%~dp0"
echo ============================================
echo   南京分行班子成员日程表 一键生成
echo   源文件：见 config.json 里的 source
echo ============================================
echo.
python build.py --dedupe merge %*
echo.
if errorlevel 1 (
  echo [失败] 请把上面的提示发给小宝看。
) else (
  echo [完成] 三份表已输出到 output 文件夹。
  start "" "%~dp0output"
)
echo.
pause
