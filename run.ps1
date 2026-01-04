# PowerShell helper to create .env quickly
$bot = Read-Host "Введите BOT_TOKEN (из BotFather)"
if (-not $bot) { Write-Host "BOT_TOKEN обязателен."; exit 1 }
$admin = Read-Host "Введите ADMIN_CHAT_ID (опционально)"
$amo = Read-Host "Введите AMO_TOKEN (опционально)"
$sub = Read-Host "Введите AMO_SUBDOMAIN (опционально)"

$content = @"
BOT_TOKEN=$bot
ADMIN_CHAT_ID=$admin
AMO_TOKEN=$amo
AMO_SUBDOMAIN=$sub
PROMOS_ENDPOINT=http://127.0.0.1:8000/promos
DATABASE_URL=sqlite:///./db.sqlite
LOG_LEVEL=INFO
"@

Set-Content -Path .env -Value $content -Encoding UTF8
Write-Host ".env создан. Запустите: python main.py" -ForegroundColor Green
