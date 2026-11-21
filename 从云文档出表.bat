@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 从腾讯文档生成日程表

echo ============================================================
echo   从腾讯文档读取填报内容，生成三份日程表
echo ============================================================
echo.

rem ---- 要读哪份文档 ----
set DOC_ID=WDgpZLEjRwaG
if not "%~1"=="" set DOC_ID=%~1

rem ---- 快照开关：留空=读写快照（当日变动会标蓝）；填 --no-snapshot 则不标 ----
set SNAP=

echo 文档：%DOC_ID%
echo.

"%PY%" build.py --doc %DOC_ID% --no-backup %SNAP% --dedupe merge

if errorlevel 1 (
    echo.
    echo ------------------------------------------------------------
    echo  [失败] 请把上面的红字信息发给助手
    echo ------------------------------------------------------------
)

echo.
echo 按任意键关闭窗口...
pause >nul
