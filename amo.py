import os
import httpx
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Читаем переменные окружения внутри функций, чтобы изменения в `.env` применялись без повторного импорта
ERROR_LOG = "amo_errors.log"


class AMOError(Exception):
    pass


async def _request(method: str, path: str, json_data: Optional[dict] = None, timeout: int = 10) -> httpx.Response:
    # Читаем конфигурацию в рантайме
    AMO_TOKEN = os.getenv("AMO_TOKEN")
    AMO_SUBDOMAIN = os.getenv("AMO_SUBDOMAIN")
    BASE_URL = f"https://{AMO_SUBDOMAIN}.amocrm.ru" if AMO_SUBDOMAIN else None
    if not AMO_TOKEN or not BASE_URL:
        raise AMOError("AMO_TOKEN или AMO_SUBDOMAIN не настроены")
    url = f"{BASE_URL}{path}"
    headers = {"Authorization": f"Bearer {AMO_TOKEN}", "Content-Type": "application/json"}
    async with httpx.AsyncClient() as client:
        try:
            r = await client.request(method, url, json=json_data, headers=headers, timeout=timeout)
            return r
        except httpx.RequestError as e:
            logger.exception("HTTP error when calling AMO: %s", e)
            raise AMOError(f"Network error: {e}")


async def _find_phone_field_id() -> Optional[int]:
    """Попытаться получить список полей контакта и найти поле телефона по коду или имени"""
    try:
        r = await _request("GET", "/api/v4/contacts/custom_fields")
        if r.status_code == 401:
            raise AMOError("AMO: unauthorized (401) — проверьте AMO_TOKEN")
        r.raise_for_status()
        data = r.json() or []
        for f in data:
            code = f.get("code") or ""
            name = f.get("name") or ""
            if code.upper() == "PHONE" or "телефон" in name.lower() or "phone" in name.lower():
                return f.get("id")
    except AMOError:
        raise
    except Exception:
        logger.exception("Failed to fetch custom fields from AMO")
    return None


async def create_contact(name: str, phone: str) -> dict:
    """Создаёт контакт в AMO CRM (через api v4). Возвращает ответ или выкидывает AMOError."""
    # Дополнительная проверка конфигурации на всякий случай (читаем в рантайме)
    if not os.getenv("AMO_TOKEN") or not os.getenv("AMO_SUBDOMAIN"):
        raise AMOError("AMO_TOKEN или AMO_SUBDOMAIN не настроены")

    payload = {"name": name}
    if phone:
        field_id = await _find_phone_field_id()
        cf = {"values": [{"value": phone, "enum_code": "MOB"}]}
        if field_id:
            cf["field_id"] = field_id
        else:
            # если не нашли id, попробуем указать field_code — часто принимается
            cf["field_code"] = "PHONE"
        payload["custom_fields_values"] = [cf]

    try:
        r = await _request("POST", "/api/v4/contacts", json_data=payload)
    except AMOError:
        raise
    # Логируем подробный ответ для отладки при ошибках (статус, заголовки и тело)
    if r.status_code not in (200, 201):
        try:
            text = r.text
        except Exception:
            text = "<unreadable response body>"
        headers = dict(r.headers or {})
        logger.error("AMO create contact failed: %s; headers=%s; body=%s", r.status_code, headers, text)
        try:
            with open(ERROR_LOG, "a", encoding="utf-8") as ef:
                ef.write(f"STATUS: {r.status_code}\nHEADERS: {headers}\nBODY: {repr(text)}\n\n")
        except Exception:
            logger.exception("Failed to write AMO error log")

        if r.status_code == 401:
            raise AMOError("AMO: authentication failed (401). Проверьте AMO_TOKEN")
        if r.status_code == 402:
            # 402 обычно означает проблему с платёжной информацией/подпиской или лимитами аккаунта
            raise AMOError("AMO: запрос отклонён (402). Проверьте состояние аккаунта (подписку/баланс/ограничения) и права интеграции.")

        raise AMOError(f"Failed to create contact in AMO: {r.status_code} {text}")

    try:
        return r.json()
    except Exception:
        logger.exception("Failed to parse AMO response JSON")
        return {"raw": r.text}
