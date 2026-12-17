from datetime import datetime, date, timezone
from dataclasses import dataclass
import logging
import re
from .kb import tokens, fts_terms
from .llm import summarize

DISTRICTS = (
    "Адмиралтейский", "Василеостровский", "Выборгский", "Калининский", "Кировский",
    "Колпинский", "Красногвардейский", "Красносельский", "Кронштадтский", "Курортный",
    "Московский", "Невский", "Петроградский", "Петродворцовый", "Приморский",
    "Пушкинский", "Фрунзенский", "Центральный",
)
MENU = {
    "🗳 Как проголосовать?": "voting",
    "📍 Найти участок": "polling-place",
    "📋 Права избирателя": "rights",
    "🏛 Комиссии районов": "districts",
    "⚖️ Что делать при нарушении?": "complaint",
    "📚 Законы и документы": "laws",
    "📄 Законопроекты": "bill",
    "🔎 Задать вопрос": "question",
    "📎 Источники": "sources",
    "ℹ️ О проекте": "about",
}
SOURCE_LINKS = ("ЦИК России — https://www.cikrf.ru/\n"
                "Вестник СПбИК — https://vestnik.spbik.spb.ru/\n"
                "Правовая информация — https://pravo.gov.ru/\n"
                "СОЗД — https://sozd.duma.gov.ru/\n"
                "Администрация Санкт-Петербурга — https://www.gov.spb.ru/")
UNKNOWN = "В локальной базе нет достаточных сведений для ответа. Уточните тему либо проверьте официальный источник.\n" + SOURCE_LINKS
NEUTRAL = ("Бот не рекомендует кандидатов или партии, не убеждает голосовать или не голосовать "
           "и не составляет агитационные материалы. Можно запросить официальные сведения о процедурах и документах.\n" + SOURCE_LINKS)
# Это защитные правила маршрутизации, а не полноценный классификатор политических запросов.
PERSUASION = re.compile(r"за\s+кого|кого\s+(?:выбрать|поддержать)|агитац|агитир|убежд|убеди|проголосуй|не\s+голосуй|призыв|пропаганд|манипулир|лучший\s+кандидат|какую\s+партию|таргет", re.I)

@dataclass(frozen=True)
class Reply:
    text: str
    cards: tuple = ()
    ai_used: bool = False

class Service:
    def __init__(self, config, kb):
        self.config, self.kb = config, kb

    def render(self, cards, note=""):
        content = []
        today = datetime.now(timezone.utc).date()
        for i,c in enumerate(cards, 1):
            age = (today - date.fromisoformat(c.reviewed)).days
            warn = " · требует повторной проверки" if age > self.config.review_age else ""
            source = c.url or "синтетические учебные данные"
            content.append(f"[{i}] {c.title}\n{c.text}\nИсточник: {source}\nДата подготовки/сверки карточки: {c.reviewed}{warn}")
        prefix = "Учебный технический пример. Данные вымышлены.\n\n" if self.config.domain == "technical" else "Справка из локальной базы, не результат онлайн-проверки.\n\n"
        return Reply(prefix + "\n\n".join(content) + ("\n\n"+note if note else ""), tuple(cards))

    def query(self, raw, chat_id=None, use_ai=False, offline=False):
        raw = raw.strip()
        if not raw or len(raw) > 600:
            return Reply("Введите короткий текстовый вопрос до 600 символов. Не отправляйте персональные данные.")
        domain = self.config.domain
        if domain == "voters" and PERSUASION.search(raw):
            return Reply(NEUTRAL)
        if domain == "voters":
            if re.search(r"\b(?:паспорт|снилс)\s*[:=]?\s*\d|(?:\+7|8)[\s(\-]*\d{3}|\b\d{4}\s+\d{6}\b", raw, re.I):
                return Reply("Не отправляйте персональные данные. Для поиска участка введите адрес только в официальном сервисе: https://www.cikrf.ru/digital-services/naydi-svoy-izbiratelnyy-uchastok/")
            if re.search(r"https?://", raw, re.I):
                if re.search(r"^https://sozd\.duma\.gov\.ru/(?:bill|oz)(?:/|$)", raw.strip(), re.I):
                    return Reply("Откройте карточку законопроекта на https://sozd.duma.gov.ru/. Автоматическая загрузка и анализ ссылок в текущей версии не реализованы. Редактор базы может импортировать проверенный текст документа.")
                return Reply("Бот не открывает присланные ссылки. Поиск выполняется только в проверенной локальной базе.\n"+SOURCE_LINKS)
        cards = self.kb.search(raw, domain, limit=3)
        # Обычный запрос показывает самую релевантную карточку. Для импортированного
        # документа допускаются смежные найденные фрагменты того же документа.
        if cards:
            top = cards[0]
            prefix = top.id.rsplit("-",1)[0]
            cards = [c for c in cards if c.id.rsplit("-",1)[0] == prefix] if top.kind == "excerpt" else [top]
        if not cards:
            return Reply(UNKNOWN if domain == "voters" else "В учебной технической базе сведений нет.")
        base = self.render(cards)
        if not use_ai:
            return base
        cfg = self.config
        if cfg.ai_provider == "off":
            return self.render(cards, "ИИ отключён. Показана справка из базы.")
        if not offline and chat_id not in cfg.ai_allowed_chats:
            return self.render(cards, "ИИ не разрешён для этого чата. Показана справка из базы.")
        today = datetime.now(timezone.utc).date()
        if any((today-date.fromisoformat(c.reviewed)).days > cfg.review_age for c in cards):
            return self.render(cards, "ИИ не запущен: требуется повторная проверка источников.")
        if not self.kb.reserve_call(cfg.ai_limit):
            return self.render(cards, "Дневной лимит ИИ исчерпан. Показана справка из базы.")
        try:
            answer = summarize(cfg, cards)
        except Exception as e:
            # Не записываем пользовательский вопрос, тело ответа, URL API и ключи.
            logging.warning("ИИ недоступен: %s", type(e).__name__)
            return self.render(cards, "ИИ временно недоступен. Показана справка из базы.")
        return Reply("Черновое пояснение ИИ (проверьте по карточкам).\n"+answer+"\n\n"+base.text, tuple(cards), True)

    def handle_text(self, text, chat_id=None):
        clean = text.strip()
        cmd, _, arg = clean.partition(" ")
        cmd = cmd.split("@")[0].lower()
        domain = self.config.domain
        if cmd == "/id":
            return Reply(f"ID этого чата: {chat_id}" if chat_id is not None else "Команда доступна в Telegram.")
        if cmd in {"/start", "/help"}:
            if domain == "technical":
                return Reply("Учебный технический помощник. Спросите «Почему остановился насос Н-12?». /ai вопрос — опциональное пояснение. Данные вымышлены.")
            return Reply("Помощник избирателя — Санкт-Петербург\n"
                         "Независимый учебный проект, не официальный бот избиркома. "
                         "Выберите раздел или задайте справочный вопрос. /ai вопрос — пояснение ИИ, если разрешено администратором. "
                         "Не отправляйте паспортные данные, адрес проживания и другие персональные сведения. "
                         "Сообщения не сохраняются приложением; Telegram обрабатывает их по собственным правилам.")
        if cmd == "/ai":
            return self.query(arg, chat_id, use_ai=True)
        if domain == "technical":
            return self.query(clean, chat_id)
        if cmd == "/sources" or MENU.get(clean) == "sources":
            return Reply(SOURCE_LINKS)
        if MENU.get(clean) == "about":
            return Reply("Независимый открытый учебный проект. Только нейтральная справочная информация. "
                         "Поиск по локальной базе, дата проверки карточки и ссылки. "
                         "Бот не является официальным сервисом и не оказывает юридические услуги.")
        if MENU.get(clean) == "question":
            return Reply("Напишите вопрос, например «Где найти избирательный участок?»")
        if cmd == "/districts" or MENU.get(clean) == "districts":
            return Reply("Выберите район, отправив его название:\n" + "\n".join(DISTRICTS)
                         + "\n\nАктуальные комиссии: https://vestnik.spbik.spb.ru/")
        if clean.casefold().removesuffix(" район") in {x.casefold() for x in DISTRICTS}:
            return Reply(f"{clean}\nОткройте раздел территориальных комиссий Вестника СПбИК и проверьте комиссию по адресу через ЦИК. "
                         "Прямой справочник ТИК по районам ещё не импортирован.\n"
                         "https://vestnik.spbik.spb.ru/\nhttps://www.cikrf.ru/digital-services/naydi-svoy-izbiratelnyy-uchastok/")
        if clean in MENU:
            c = self.kb.get(MENU[clean], domain)
            if c:
                return self.render([c])
        if cmd.startswith("/"):
            return Reply("Неизвестная команда. Используйте /help.")
        return self.query(clean, chat_id)
