@echo off
chcp 65001 >nul
title HAMYON - Backend API va Telegram Bot
echo ========================================================
echo         HAMYON Tizimini Ishga Tushirish (v2.0)
echo ========================================================
echo.
echo 1. Telegram Bot va FastAPI server ishga tushirilmoqda...
echo    - API Server: http://127.0.0.1:8000
echo    - Swagger Docs: http://127.0.0.1:8000/docs
echo    - Telegram Bot: Faol (@hamyon_hisobi_bot)
echo.
echo To'xtatish uchun: Ctrl + C
echo ========================================================
cd /d D:\hamyon
python main.py
pause
