@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem ---- 选解释器：优先用装了 openpyxl 的 venv，找不到再退回系统 python ----
set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"

echo.
echo   配置邮件发送与手机推送
echo   ============================================
echo   需要准备两样东西：
echo     1. QQ 邮箱 SMTP 授权码（不是 QQ 密码）
echo        mail.qq.com - 设置 - 账号 - 开启 IMAP/SMTP 服务
echo     2. PushPlus token
echo        pushplus.plus 微信扫码登录后首页复制
echo.
pause
"%PY%" tools\setup_mail.py
echo.
pause
