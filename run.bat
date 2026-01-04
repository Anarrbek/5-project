@echo off
set /p BOT_TOKEN=Введите BOT_TOKEN (из BotFather): 
if "%BOT_TOKEN%"=="" (
  echo BOT_TOKEN обязателен.
  exit /b 1
)
set /p ADMIN_CHAT_ID=Введите ADMIN_CHAT_ID (опционально): 
set /p AMO_TOKEN=Введите AMO_TOKEN (опционально): 
set /p AMO_SUBDOMAIN=Введите AMO_SUBDOMAIN (опционально): 
(
  echo BOT_TOKEN=%BOT_TOKEN%
  echo ADMIN_CHAT_ID=%ADMIN_CHAT_ID%
  echo AMO_TOKEN=%AMO_TOKEN%
  echo AMO_SUBDOMAIN=%AMO_SUBDOMAIN%
  echo PROMOS_ENDPOINT=http://127.0.0.1:8000/promos
  echo DATABASE_URL=sqlite:///./db.sqlite
  echo LOG_LEVEL=INFO
) > .env

echo .env создан. Запустите: python main.py
