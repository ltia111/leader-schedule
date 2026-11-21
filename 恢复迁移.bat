@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 恢复迁移（新机器第一次跑这个）
echo.
echo  ============================================================
echo   在新机器上把项目装好：数据放回位、路径改成新机器的
echo  ============================================================
echo.
echo   先确认两件事：
echo     1. 已经装了 Python 3.10 以上（python --version 能跑）
echo     2. 已经装了 WorkBuddy，并连上了「腾讯文档」连接器
echo.
echo   本脚本会问你每个数据目录放到哪，
echo   直接回车 = 用原来的路径（盘符存在的话）。
echo.
"%PY%" tools\restore_migrate.py %*
set RC=%errorlevel%
echo.
if %RC%==0 (
  echo  [完成] 环境就绪
) else (
  echo  [注意] 上面列了还没解决的问题，按提示处理后再跑一次
)
echo.
pause
