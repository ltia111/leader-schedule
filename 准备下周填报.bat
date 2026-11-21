@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 准备下周填报（只翻页，不归档本周）

echo ============================================================
echo   翻页到下一周（不归档本周成品）

echo   想先归档本周，请改用「周五归档并翻页.bat」
echo   清掉上一周的行，保留你提前填好的下周行程
echo ============================================================
echo.

set DOC_ID=WDgpZLEjRwaG
if not "%~1"=="" set DOC_ID=%~1

echo [第一步] 先看看会清掉什么（这一遍不改动任何数据）
echo.
"%PY%" tools\rollover.py %DOC_ID% --dry-run

echo.
echo ------------------------------------------------------------
echo  确认上面「保留」的就是你要带到下周的内容，
echo  按任意键继续；反悔就直接关掉这个窗口。
echo ------------------------------------------------------------
pause >nul

echo.
echo [第二步] 正式翻页
echo.
"%PY%" tools\rollover.py %DOC_ID%

if errorlevel 1 (
    echo.
    echo [失败] 请把上面的信息发给助手
    echo.
    pause >nul
    exit /b 1
)

echo.
echo ============================================================
echo  翻页完成。接着生成这一周的三份表：
echo ============================================================
echo.
"%PY%" build.py --doc %DOC_ID%

echo.
echo 按任意键关闭窗口...
pause >nul
