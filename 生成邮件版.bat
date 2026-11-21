@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 生成邮件版日程表（发中层干部）

echo ============================================================
echo   生成「邮件版」日程表
echo   发给各部门正副总经理、二级分行行长、副行长
echo ------------------------------------------------------------
echo   只出这一份，不动三份主表，也不改对比基线
echo ============================================================
echo.

rem ---- 要读哪份文档 ----
set DOC_ID=WDgpZLEjRwaG
if not "%~1"=="" set DOC_ID=%~1

echo 文档：%DOC_ID%
echo.

"%PY%" build.py --doc %DOC_ID% --no-backup --dedupe merge --bulletin

if errorlevel 1 (
    echo.
    echo ------------------------------------------------------------
    echo  [失败] 请把上面的红字信息发给助手
    echo ------------------------------------------------------------
)

echo.
echo 按任意键关闭窗口...
pause >nul
