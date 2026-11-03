@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 从腾讯文档生成日程表

echo ============================================================
echo   从腾讯文档读取填报内容，生成三份日程表
echo ============================================================
echo.

rem ---- 要读哪份文档 ----
set DOC_ID=WbHATqzeoGWi
if not "%~1"=="" set DOC_ID=%~1

rem ---- 测试阶段不写快照，避免污染正式基线 ----
rem 正式使用时，把下面这行改成 set SNAP=
set SNAP=--no-snapshot

echo 文档：%DOC_ID%
echo.

python build.py --doc %DOC_ID% --no-backup %SNAP%

if errorlevel 1 (
    echo.
    echo ------------------------------------------------------------
    echo  [失败] 请把上面的红字信息发给助手
    echo ------------------------------------------------------------
)

echo.
echo 按任意键关闭窗口...
pause >nul
