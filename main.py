import os






import logging
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
from aiogram.types import Message
from dotenv import load_dotenv
import httpx
import asyncio
import json
import time
from amo import create_contact
from pathlib import Path
import shutil
import sys

# Если `.env` отсутствует, копируем `.env.example` → `.env` и просим заполнить
env_path = Path('.') / '.env'
example_path = Path('.') / '.env.example'
if not env_path.exists():

    if example_path.exists():
        shutil.copy(example_path, env_path)
        print("Создан файл `.env` из `.env.example`. Пожалуйста, заполните значения в `.env` (BOT_TOKEN и другие) и перезапустите бота.")
        sys.exit(0)
    else:
        print("Не найден `.env` и `.env.example`. Создайте `.env` и заполните BOT_TOKEN.")
        sys.exit(1)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
admin_raw = os.getenv("ADMIN_CHAT_ID", "")
try:
    ADMIN_CHAT_ID = int(admin_raw) if admin_raw else None
except ValueError:
    logging.getLogger(__name__).warning("ADMIN_CHAT_ID указан некорректно: %s", admin_raw)
    ADMIN_CHAT_ID = None

PROMOS_ENDPOINT = os.getenv("PROMOS_ENDPOINT", "http://127.0.0.1:8000/promos")

# Настройка логирования с ротацией
LOG_FILE = os.getenv("LOG_FILE", "bot.log")
from logging.handlers import RotatingFileHandler
handler = RotatingFileHandler(LOG_FILE, maxBytes=5*1024*1024, backupCount=3, encoding='utf-8')
formatter = logging.Formatter('%(asctime)s %(levelname)s: %(message)s')
handler.setFormatter(formatter)
logger = logging.getLogger(__name__)
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
logger.addHandler(handler)
# также вывод в stderr
console = logging.StreamHandler()
console.setFormatter(formatter)
logger.addHandler(console)

if not BOT_TOKEN:
    print("BOT_TOKEN не установлен. Заполните `.env` или экспортируйте переменную окружения BOT_TOKEN.")
    sys.exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Правильная инициализация клавиатуры для aiogram v3: указываем параметр `keyboard`.
KB = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="Отправить контакт", request_contact=True)],
        [KeyboardButton(text="Актуальные акции")],
        [KeyboardButton(text="Чат с оператором")],
    ],
    resize_keyboard=True,
)

# Файлы для локального хранения
PENDING_FILE = "pending_contacts.jsonl"
BACKUP_FILE = "contacts_backup.jsonl"
EXPORTED_FILE = "exported_contacts.jsonl"
FAILED_FILE = "failed_contacts.jsonl"
PENDING_NOTIFY_FLAG = "pending_notified.flag"
PENDING_NOTIFY_THRESHOLD = int(os.getenv("PENDING_NOTIFY_THRESHOLD", "5"))

# Retry/backoff settings
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "5"))
BACKOFF_BASE = int(os.getenv("BACKOFF_BASE", "60"))  # seconds

# Флаги/файлы для оповещений
AMO_402_FLAG = "amo_402_notified"
AMO_ERROR_LOG = "amo_errors.log"


# Вспомогательные функции для локального сохранения и повторной отправки
def append_jsonl(path: str, obj: dict):
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("Не удалось записать в %s", path)


def load_jsonl(path: str) -> list:
    items = []
    if not os.path.exists(path):
        return items
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    items.append(json.loads(line))
                except Exception:
                    logger.exception("Invalid json line in %s: %s", path, line)
    except Exception:
        logger.exception("Failed to read %s", path)
    return items


def write_jsonl(path: str, items: list):
    try:
        with open(path, "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("Failed to write %s", path)


async def try_send_contact_to_amo(contact_data: dict) -> tuple[bool, dict | str]:
    # Если AMO не настроен — не вызываем API и не логируем стектрейс, просто возвращаем причину
    if not os.getenv("AMO_TOKEN") or not os.getenv("AMO_SUBDOMAIN"):
        logger.info("AMO не настроен — контакт будет поставлен в очередь: %s", {"phone": contact_data.get("phone")})
        return False, "AMO not configured"
    try:
        res = await create_contact(name=contact_data.get("name", ""), phone=contact_data["phone"])
        return True, res
    except Exception as e:
        # Логируем ошибку
        logger.exception("AMO create failed for %s: %s", contact_data, e)
        err = str(e)
        # Если получаем 402 — уведомляем администратора один раз
        if ("402" in err or "Payment Required" in err) and ADMIN_CHAT_ID:
            try:
                if not os.path.exists(AMO_402_FLAG):
                    # Подготовим небольшой tail из amo_errors.log
                    tail = "(amo_errors.log отсутствует)"
                    try:
                        if os.path.exists(AMO_ERROR_LOG):
                            with open(AMO_ERROR_LOG, "r", encoding="utf-8") as ef:
                                lines = ef.readlines()
                                tail_lines = lines[-10:]
                                tail = "\n" + "".join(tail_lines)
                    except Exception:
                        logger.exception("Failed to read amo_errors.log for tail")

                    notify_text = (
                        "Внимание: AMO возвращает 402 (Payment Required). Проверьте состояние подписки/баланс/права интеграции.\n"
                        "Последние строки amo_errors.log:" + tail + "\n\n"
                        "Команды: /amo_log — полный лог, /clear_amo_flag — сбросить флаг уведомления."
                    )

                    await bot.send_message(ADMIN_CHAT_ID, notify_text)
                    with open(AMO_402_FLAG, "w", encoding="utf-8") as f:
                        f.write(str(int(time.time())))
            except Exception:
                logger.exception("Failed to notify admin about AMO 402")
        return False, err

async def pending_worker():
    """Фоновая задача: пытается отправлять отложенные контакты в AMO каждые 60 секунд."""
    while True:
        if not os.path.exists(PENDING_FILE):
            await asyncio.sleep(10)
            continue
        try:
            with open(PENDING_FILE, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except Exception:
            logger.exception("Failed to read pending file")
            await asyncio.sleep(60)
            continue

        remaining = []
        # Переносим в структуру для обработки: поддерживаем retry_count и next_attempt
        pending = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                # инициализация полей
                obj.setdefault("retry_count", 0)
                obj.setdefault("next_attempt", int(time.time()))
                pending.append(obj)
            except Exception:
                logger.exception("Invalid json in pending file: %s", line)
                continue

        now_ts = int(time.time())
        remaining = []
        for obj in pending:
            # если ещё не время пытаться — оставляем в очереди
            if obj.get("next_attempt", 0) > now_ts:
                remaining.append(obj)
                continue
            ok, _ = await try_send_contact_to_amo(obj)
            if not ok:
                obj["retry_count"] = obj.get("retry_count", 0) + 1
                if obj["retry_count"] >= MAX_RETRIES:
                    # переместить в failed и уведомить админа
                    append_jsonl(FAILED_FILE, obj)
                    try:
                        if ADMIN_CHAT_ID:
                            await bot.send_message(ADMIN_CHAT_ID, f"Контакт {obj.get('phone')} перемещён в {FAILED_FILE} после {obj['retry_count']} попыток.")
                    except Exception:
                        logger.exception("Failed to notify admin about failed contact")
                else:
                    # выставляем next_attempt с экспоненциальным бэкоффом
                    backoff = BACKOFF_BASE * (2 ** (obj["retry_count"] - 1))
                    obj["next_attempt"] = now_ts + backoff
                    remaining.append(obj)
                    logger.info("Contact %s failed, retry_count=%s, next attempt in %s seconds", obj.get("phone"), obj["retry_count"], backoff)
            else:
                logger.info("Pending contact sent: %s", obj)

        # Записываем оставшиеся в файл
        if remaining:
            try:
                write_jsonl(PENDING_FILE, remaining)
            except Exception:
                logger.exception("Failed to write remaining pending file")
        else:
            try:
                os.remove(PENDING_FILE)
            except FileNotFoundError:
                pass
            except Exception:
                logger.exception("Failed to remove pending file")
            # сбрасываем флаг уведомления, если очередь опустела
            try:
                if os.path.exists(PENDING_NOTIFY_FLAG):
                    os.remove(PENDING_NOTIFY_FLAG)
            except Exception:
                logger.exception("Failed to remove pending notify flag")

        # Уведомление администратора, если накопилось много записей
        try:
            if len(lines) >= PENDING_NOTIFY_THRESHOLD and ADMIN_CHAT_ID and not os.path.exists(PENDING_NOTIFY_FLAG):
                try:
                    await bot.send_message(ADMIN_CHAT_ID, f"В очереди отложенных контактов {len(lines)}. Используйте /export_pending для выгрузки.")
                    with open(PENDING_NOTIFY_FLAG, "w", encoding="utf-8") as pf:
                        pf.write(str(int(time.time())))
                except Exception:
                    logger.exception("Failed to notify admin about pending contacts")
        except Exception:
            logger.exception("Error during pending notify check")

        if remaining:
            try:
                with open(PENDING_FILE, "w", encoding="utf-8") as f:
                    f.writelines(remaining)
            except Exception:
                logger.exception("Failed to write remaining pending file")
        else:
            try:
                os.remove(PENDING_FILE)
            except FileNotFoundError:
                pass
            except Exception:
                logger.exception("Failed to remove pending file")
            # сбрасываем флаг уведомления, если очередь опустела
            try:
                if os.path.exists(PENDING_NOTIFY_FLAG):
                    os.remove(PENDING_NOTIFY_FLAG)
            except Exception:
                logger.exception("Failed to remove pending notify flag")

        await asyncio.sleep(60)


@dp.message(Command(commands=["start"]))
async def start(m: Message):
    await m.answer("Добро пожаловать! Хотите оставить контакт, чтобы мы могли с вами связаться?", reply_markup=KB)

@dp.message(lambda message: message.contact is not None)
async def handle_contact(m: Message):
    contact = m.contact
    phone = contact.phone_number
    name = contact.first_name or ""
    contact_data = {"name": name, "phone": phone, "user_id": m.from_user.id, "timestamp": int(time.time())}

    # Сохраняем в локальный бэкап всегда
    append_jsonl(BACKUP_FILE, contact_data)

    # Если AMO не настроен — сохраняем в очередь и уведомляем администратора (один раз)
    if not os.getenv("AMO_TOKEN") or not os.getenv("AMO_SUBDOMAIN"):
        append_jsonl(PENDING_FILE, contact_data)
        await m.answer("Спасибо! Мы получили ваши данные, но интеграция с AMO CRM ещё не настроена. Ваши данные сохранены и будут отправлены вручную.")
        try:
            flag_file = "amo_missing_notified"
            if ADMIN_CHAT_ID and not os.path.exists(flag_file):
                await bot.send_message(ADMIN_CHAT_ID, f"Внимание: AMO CRM не настроена. Сохранён контакт: {contact_data}")
                with open(flag_file, "w", encoding="utf-8") as f:
                    f.write(str(int(time.time())))
        except Exception:
            logger.exception("Failed to notify admin about missing AMO config")
        return

    await m.answer("Спасибо! Мы получили ваши данные и попытаемся сохранить их в CRM.")
    ok, res = await try_send_contact_to_amo(contact_data)
    if ok:
        logger.info("Created contact in AMO: %s", res)
        await m.answer("Контакт успешно создан в CRM.")
    else:
        # Добавляем в очередь на повторную отправку
        append_jsonl(PENDING_FILE, contact_data)
        await m.answer("К сожалению, не удалось сохранить контакт в CRM. Мы сохраним ваши данные и попробуем отправить позже.")


@dp.message(lambda message: message.text == "Актуальные акции")
async def promos(m: Message):
    await m.answer("Запрашиваю актуальные акции...")
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(PROMOS_ENDPOINT, timeout=10)
            r.raise_for_status()
            promos = r.json()
            if not promos:
                await m.answer("На данный момент нет активных акций.")
                return
            for p in promos:
                text = f"*{p.get('title')}*\n{p.get('description')}"
                await m.answer(text, parse_mode='Markdown')
    except Exception as e:
        logger.exception("Failed to fetch promos")
        await m.answer("Не удалось получить список акций. Попробуйте позже.")

@dp.message(lambda message: message.text == "Чат с оператором")
async def chat_start(m: Message):
    await m.answer("Напишите сообщение, и мы перешлем его оператору. Пожалуйста, опишите ваш вопрос.")

@dp.message()
async def forward_to_admin(m: Message):
    # Простая логика: если это личные сообщения с пользователем (не команда), пересылаем в ADMIN_CHAT_ID
    if m.chat.type == "private" and m.text and m.text not in ["Актуальные акции", "Чат с оператором"]:
        if ADMIN_CHAT_ID:
            try:
                # Пересылать с подписью
                fwd_text = f"Сообщение от {m.from_user.full_name} (id={m.from_user.id}):\n{m.text}"
                await bot.send_message(ADMIN_CHAT_ID, fwd_text)
                await m.answer("Ваше сообщение отправлено операторам. Они ответят вам здесь.")
            except Exception:
                logger.exception("Failed to forward message")
                await m.answer("Не удалось отправить сообщение операторам. Попробуйте позже.")
        else:
            logger.warning("ADMIN_CHAT_ID не указан, сообщение от %s сохранено локально", m.from_user.id)
            # Сохраняем сообщение локально, чтобы потом вручную проверить
            try:
                with open("pending_messages.txt", "a", encoding="utf-8") as f:
                    f.write(f"{m.from_user.id}|{m.from_user.full_name}|{m.text}\n")
            except Exception:
                logger.exception("Failed to write pending message")
            await m.answer("Операторы сейчас не настроены. Пожалуйста, оставьте контакт, чтобы мы могли связаться с вами.")

# Команды админа для просмотра и принудительной повторной отправки
@dp.message(Command(commands=["pending"]))
async def cmd_pending(m: Message):
    if not ADMIN_CHAT_ID or m.from_user.id != ADMIN_CHAT_ID:
        return
    if not os.path.exists(PENDING_FILE):
        await m.answer("Очередь пустая.")
        return
    try:
        with open(PENDING_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        logger.exception("Failed to read pending file for admin command")
        await m.answer("Не удалось прочитать очередь.")
        return
    await m.answer(f"В очереди {len(lines)} контактов. Показ первых 5:")
    for line in lines[:5]:
        try:
            data = json.loads(line)
            await m.answer(json.dumps(data, ensure_ascii=False))
        except Exception:
            await m.answer(line)

@dp.message(Command(commands=["retry_pending"]))
async def cmd_retry_pending(m: Message):
    if not ADMIN_CHAT_ID or m.from_user.id != ADMIN_CHAT_ID:
        return
    await m.answer("Запущена немедленная попытка отправки отложенных контактов.")
    # Просто запустим worker один раз
    try:
        # call the worker loop body once
        if not os.path.exists(PENDING_FILE):
            await m.answer("Очередь пуста")
            return
        with open(PENDING_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
        remaining = []
        for line in lines:
            try:
                data = json.loads(line)
            except Exception:
                continue
            ok, _ = await try_send_contact_to_amo(data)
            if not ok:
                remaining.append(line)
        if remaining:
            with open(PENDING_FILE, "w", encoding="utf-8") as f:
                f.writelines(remaining)
            await m.answer(f"Осталось в очереди {len(remaining)} контактов")
        else:
            try:
                os.remove(PENDING_FILE)
            except Exception:
                pass
            await m.answer("Очередь успешно опустела")
    except Exception:
        logger.exception("Failed retrying pending")
        await m.answer("Ошибка при повторной отправке")

# --- Админ: управление флагами и логом AMO ---
@dp.message(Command(commands=["clear_amo_flag"]))
async def cmd_clear_amo_flag(m: Message):
    if not ADMIN_CHAT_ID or m.from_user.id != ADMIN_CHAT_ID:
        return
    try:
        if os.path.exists(AMO_402_FLAG):
            os.remove(AMO_402_FLAG)
            await m.answer("Флаг AMO 402 сброшен.")
        else:
            await m.answer("Флаг AMO 402 не установлен.")
    except Exception:
        logger.exception("Failed to clear AMO flag")
        await m.answer("Ошибка при сбросе флага.")

@dp.message(Command(commands=["amo_log"]))
async def cmd_amo_log(m: Message):
    if not ADMIN_CHAT_ID or m.from_user.id != ADMIN_CHAT_ID:
        return
    if os.path.exists(AMO_ERROR_LOG):
        try:
            await bot.send_document(ADMIN_CHAT_ID, open(AMO_ERROR_LOG, "rb"))
        except Exception:
            logger.exception("Failed to send AMO log")
            await m.answer("Не удалось отправить лог AMO.")
    else:
        await m.answer("Файл amo_errors.log не найден.")

# Экспорт отложенных контактов в CSV и отправка админу
@dp.message(Command(commands=["export_pending"]))
async def cmd_export_pending(m: Message):
    if not ADMIN_CHAT_ID or m.from_user.id != ADMIN_CHAT_ID:
        return
    if not os.path.exists(PENDING_FILE):
        await m.answer("Очередь пуста.")
        return
    try:
        import csv
        rows = []
        with open(PENDING_FILE, "r", encoding="utf-8") as f:
            lines = [l for l in f.readlines() if l.strip()]
        for line in lines:
            try:
                data = json.loads(line)
            except Exception:
                continue
            rows.append({
                "timestamp": data.get("timestamp"),
                "user_id": data.get("user_id"),
                "name": data.get("name"),
                "phone": data.get("phone"),
            })
        if not rows:
            await m.answer("Нет данных для экспорта.")
            return
        csv_path = "pending_export.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=["timestamp", "user_id", "name", "phone"])
            writer.writeheader()
            for r in rows:
                writer.writerow(r)
        # Отправляем файл админу
        await bot.send_document(ADMIN_CHAT_ID, open(csv_path, "rb"))
        # Переносим экспортированные записи в файл exported
        with open(EXPORTED_FILE, "a", encoding="utf-8") as ef:
            for line in lines:
                ef.write(line)
        # Очищаем очередь
        os.remove(PENDING_FILE)
        # Сбрасываем флаг уведомления
        try:
            if os.path.exists(PENDING_NOTIFY_FLAG):
                os.remove(PENDING_NOTIFY_FLAG)
        except Exception:
            logger.exception("Failed to remove pending notify flag after export")
        await m.answer(f"Экспорт выполнен, файл отправлен админу (строк: {len(rows)}).")
    except Exception:
        logger.exception("Failed exporting pending contacts")
        await m.answer("Ошибка при экспорте очереди.")

async def main():
    worker = asyncio.create_task(pending_worker())
    try:
        await dp.start_polling(bot)
    except asyncio.CancelledError:
        logger.info("Main cancelled, shutting down")
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received, shutting down")
    finally:
        # корректно отменяем и дожидаемся фоновой задачи
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        await bot.session.close()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Прервано пользователем (KeyboardInterrupt). Выходим.")
