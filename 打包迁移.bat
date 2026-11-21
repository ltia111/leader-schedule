@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

title 打包迁移（换机器前跑这个）
echo.
echo  ============================================================
echo   把整个项目打包成一个 zip，换机器时整体搬走
echo  ============================================================
echo.
echo   会一起打包：
echo     - 全部代码和配置
echo     - config.local.json（个人路径、收件人）
echo     - data\current_doc.json（当前周记录）
echo     - snapshots\（基线快照，少了会误标"当日更新"）
echo     - secrets.json（如果配过邮件授权码）
echo     - 项目外的源表 / 成品 / 归档目录
echo.
echo   不会打包：
echo     - __pycache__、临时文件、日志
echo.
"%PY%" tools\pack_migrate.py %*
set RC=%errorlevel%
echo.
if %RC%==0 (
  echo  [完成] 把上面显示的 zip 文件拷到新机器，解压后双击「恢复迁移.bat」
) else (
  echo  [失败] 退出码 %RC%，看上面的报错
)
echo.
pause
