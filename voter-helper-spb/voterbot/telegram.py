"""Telegram Bot API: один процесс long polling, только личные чаты."""
import logging
import time
from collections import OrderedDict
from .http import post_json, RemoteError
from .service import MENU

def split_message(text, limit=1800):
    # В худшем случае 1800 Unicode codepoints занимают 3600 UTF-16 units.
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit+1)
        if cut <= 0:
            cut = text.rfind(" ", 0, limit+1)
        if cut <= 0:
            cut = limit
        yield text[:cut]
        text = text[cut:].lstrip("\n ")
    if text:
        yield text

class Telegram:
    def __init__(self, token):
        self.base = "https://api.telegram.org/bot" + token + "/"

    def call(self, method, data=None, timeout=20):
        result = post_json(self.base + method, data or {}, timeout=timeout)
        if not isinstance(result, dict) or not result.get("ok"):
            if not isinstance(result, dict):
                raise RemoteError()
            raise RemoteError(result.get("error_code", 0),
                              result.get("parameters", {}).get("retry_after", 0))
        return result.get("result")

    def send(self, chat_id, text, keyboard=None):
        for i,part in enumerate(split_message(text)):
            payload = {"chat_id":chat_id, "text":part,
                       "link_preview_options":{"is_disabled":True}}
            if i == 0 and keyboard:
                payload["reply_markup"] = keyboard
            try:
                self.call("sendMessage", payload)
            except RemoteError as e:
                if e.status != 429:
                    raise
                time.sleep(min(max(e.retry_after, 1), 60))
                self.call("sendMessage", payload)

class RateLimiter:
    def __init__(self, interval=1.5, max_entries=10000):
        self.interval, self.max_entries = interval, max_entries
        self.last = OrderedDict()
    def allow(self, chat_id):
        now = time.monotonic()
        if now - self.last.get(chat_id, -1e9) < self.interval:
            return False
        self.last[chat_id] = now
        self.last.move_to_end(chat_id)
        while len(self.last) > self.max_entries:
            self.last.popitem(last=False)
        return True

def keyboard(domain):
    if domain == "technical":
        return {"remove_keyboard":True}
    labels = list(MENU)
    return {"keyboard":[[{"text":x} for x in labels[i:i+2]]
                         for i in range(0,len(labels),2)],"resize_keyboard":True}

def handle_update(api, service, update, limiter):
    msg = update.get("message")
    if not isinstance(msg, dict) or msg.get("from",{}).get("is_bot"):
        return
    chat = msg.get("chat",{})
    if chat.get("type") != "private" or not isinstance(chat.get("id"), int):
        return
    chat_id = chat["id"]
    if not limiter.allow(chat_id):
        return
    text = msg.get("text")
    if not isinstance(text, str):
        api.send(chat_id, "Отправьте текстовый вопрос. Бот не принимает файлы и изображения.")
        return
    reply = service.handle_text(text, chat_id)
    api.send(chat_id, reply.text, keyboard(service.config.domain))

def run_polling(config, service):
    config.require_telegram()
    api = Telegram(config.telegram_token)
    try:
        profile = api.call("getMe")
        webhook = api.call("getWebhookInfo")
        if webhook.get("url"):
            raise ValueError("У бота включен webhook. Отключите его в старом приложении перед запуском long polling.")
        api.call("setMyCommands", {"commands":[
            {"command":"start","description":"Главное меню"},
            {"command":"help","description":"Помощь"},
            {"command":"sources","description":"Официальные источники"},
            {"command":"districts","description":"Районы Санкт-Петербурга"},
            {"command":"ai","description":"Пояснение ИИ (если разрешено)"},
            {"command":"id","description":"ID личного чата"},
        ]})
    except RemoteError as e:
        raise ValueError(f"Telegram недоступен ({e.status or 'сеть'}). Проверьте Интернет и токен.") from None
    logging.info("Бот @%s запущен. Режим %s; ИИ %s.", profile.get("username","?"),
                 config.domain, config.ai_provider)
    offset = None
    limiter = RateLimiter()
    delay = 1
    while True:
        payload = {"timeout":25, "limit":50, "allowed_updates":["message"]}
        if offset is not None:
            payload["offset"] = offset
        try:
            updates = api.call("getUpdates", payload, timeout=40)
            delay = 1
        except RemoteError as e:
            if e.status in {401, 403, 409}:
                raise ValueError("Telegram отклонил polling. Проверьте токен, webhook и что запущена только одна копия.") from None
            logging.warning("Ошибка polling (%s), повтор.", e.status)
            time.sleep(min(max(delay, e.retry_after), 60))
            delay = min(delay*2, 30)
            continue
        for update in updates:
            try:
                handle_update(api, service, update, limiter)
            except Exception as e:
                # Отдельная ошибка не останавливает всё приложение; содержимое не журналируем.
                logging.warning("Не удалось обработать сообщение (%s)", type(e).__name__)
            offset = update["update_id"] + 1
