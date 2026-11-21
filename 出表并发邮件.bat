@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 从云文档出表 + 发邮件

echo ============================================================
echo   出表并发邮件
echo   1. 从腾讯文档读填报表，生成三份成品
echo   2. 三份附件发到 config.local.json 里的收件人
echo   3. 推送到手机（secrets.json 里配了通道才推）
echo ============================================================
echo.

set DOC_ID=WDgpZLEjRwaG
if not "%~1"=="" set DOC_ID=%~1

"%PY%" build.py --doc %DOC_ID% --mail --dedupe merge

if errorlevel 1 (
    echo.
    echo [失败] 上面有报错信息，把这一段发给助手。
    echo.
    pause >nul
    exit /b 1
)

echo.
echo 完成：三份表已生成，附件已随邮件发出。
pause >nul
