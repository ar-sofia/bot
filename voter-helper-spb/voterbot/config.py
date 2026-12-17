from dataclasses import dataclass, field
from pathlib import Path
import os
import re
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]

def read_env(path: Path) -> dict[str, str]:
    result = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", key.strip()):
                raise ValueError("Некорректная строка в .env")
            result[key.strip()] = value.strip().strip('"').strip("'")
    return result

@dataclass(frozen=True)
class Config:
    telegram_token: str = field(default="", repr=False)
    ai_provider: str = "off"
    ai_model: str = ""
    openai_key: str = field(default="", repr=False)
    ollama_url: str = "http://127.0.0.1:11434"
    ai_limit: int = 20
    ai_timeout: int = 45
    ai_allowed_chats: frozenset[int] = frozenset()
    domain: str = "voters"
    review_age: int = 90
    db_path: Path = ROOT / ".runtime" / "knowledge.sqlite3"

    @classmethod
    def load(cls, root=ROOT):
        e = read_env(root / ".env") | dict(os.environ)
        def number(key, default, low, high):
            value = int(e.get(key, str(default)))
            if not low <= value <= high:
                raise ValueError(f"{key}: допустимый диапазон {low}–{high}")
            return value
        c = cls(
            telegram_token=e.get("TELEGRAM_BOT_TOKEN", "").strip(),
            ai_provider=e.get("AI_PROVIDER", "off").lower(),
            ai_model=e.get("AI_MODEL", "").strip(),
            openai_key=e.get("OPENAI_API_KEY", ""),
            ollama_url=e.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            ai_limit=number("AI_DAILY_LIMIT", 20, 0, 1000),
            ai_timeout=number("AI_TIMEOUT", 45, 5, 180),
            ai_allowed_chats=frozenset(int(x.strip()) for x in e.get("AI_ALLOWED_CHAT_IDS", "").split(",") if x.strip()),
            domain=e.get("KNOWLEDGE_DOMAIN", "voters"),
            review_age=number("MAX_REVIEW_AGE_DAYS", 90, 1, 365),
            db_path=root / ".runtime" / "knowledge.sqlite3",
        )
        if c.ai_provider not in {"off", "openai", "ollama"} or c.domain not in {"voters", "technical"}:
            raise ValueError("Проверьте AI_PROVIDER и KNOWLEDGE_DOMAIN")
        if c.ai_provider != "off" and not c.ai_model:
            raise ValueError("Укажите AI_MODEL")
        if c.ai_provider == "openai" and not c.openai_key:
            raise ValueError("Укажите OPENAI_API_KEY")
        u = urlparse(c.ollama_url)
        if (u.scheme not in {"http", "https"} or u.hostname not in {"localhost", "127.0.0.1", "::1"}
                or u.username or u.password or u.path not in {"", "/"} or u.query or u.fragment):
            raise ValueError("OLLAMA_URL должен указывать на локальный сервер")
        return c

    def require_telegram(self):
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", self.telegram_token):
            raise ValueError("Укажите действительный TELEGRAM_BOT_TOKEN в .env")
