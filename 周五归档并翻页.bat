@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 周五收尾：归档本周 + 翻页到下周

echo ============================================================
echo   周五收尾
echo   1. 出本周最终三份表
echo   2. 存到 D:\workbuddy\日常工作\归档\日程表-（本周区间）
echo   3. 翻页清空，留下大家提前填的下周内容
echo   4. 文档改名到下周区间
echo ============================================================
echo.

set DOC_ID=WDgpZLEjRwaG
if not "%~1"=="" set DOC_ID=%~1

echo [第一步] 出本周最终版并归档
echo.
rem 想顺便发邮件，把下面这行的 --archive 改成 --archive --mail
"%PY%" build.py --doc %DOC_ID% --archive --dedupe merge

if errorlevel 1 (
    echo.
    echo [失败] 出表没成功，先别翻页。把上面的信息发给助手。
    echo.
    pause >nul
    exit /b 1
)

echo.
echo ------------------------------------------------------------
echo  本周成品已经存好了，接着翻页到下一周。
echo  先预览会清掉什么、会改什么名字（这一遍不动任何数据）。
echo ------------------------------------------------------------
echo.
pause >nul

"%PY%" tools\rollover.py %DOC_ID% --dry-run

echo.
echo ------------------------------------------------------------
echo  确认上面「保留」的确实是下周要带走的内容，
echo  按任意键正式翻页；反悔就直接关掉这个窗口。
echo ------------------------------------------------------------
pause >nul

echo.
echo [第二步] 正式翻页
echo.
"%PY%" tools\rollover.py %DOC_ID%

if errorlevel 1 (
    echo.
    echo [失败] 翻页出错，数据已备份在 backups\ 里，发给助手看看。
    echo.
    pause >nul
    exit /b 1
)

echo.
echo ============================================================
echo  本周收尾完成，已经进入下一周。
echo  同事打开的还是原来那个链接，直接填就行。
echo ============================================================
echo.
pause >nul
