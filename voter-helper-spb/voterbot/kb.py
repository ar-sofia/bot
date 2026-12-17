"""Редактируемая база карточек, поиск BM25 в SQLite FTS5."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
import json
import re
import sqlite3

HOSTS = ("cikrf.ru", "izbirkom.ru", "spbik.spb.ru", "gov.spb.ru", "pravo.gov.ru",
         "ksrf.ru", "duma.gov.ru", "cikrb.ru")
STOP = set("как где что когда какой какая какие могу можно ли мне мой моя мои это для на в во и или по к у из с о об а не я хочу узнать пожалуйста мне нужно подскажите расскажи про при если чем кто есть".split())

def tokens(text):
    return [w for w in re.findall(r"[а-яa-z0-9]+", text.lower().replace("ё", "е"))
            if len(w) >= 3 and w not in STOP][:24]

def fts_terms(text):
    # Короткие префиксы дают ограниченную устойчивость к русским окончаниям.
    # В запрос попадают только буквы/цифры, не операторы FTS от пользователя.
    return list(dict.fromkeys(w[:max(4, len(w)-3)] if len(w) >= 6 else w for w in tokens(text)))

def official_url(url):
    p = urlparse(url)
    return (p.scheme == "https" and p.hostname is not None and not p.username and not p.password
            and all(x not in url for x in ("\n", "\r", " ", "\\")) 
            and (p.port is None or p.port == 443)
            and any(p.hostname == h or p.hostname.endswith("." + h) for h in HOSTS))

@dataclass(frozen=True)
class Card:
    id: str
    domain: str
    title: str
    keywords: str
    text: str
    url: str
    reviewed: str
    kind: str

    @classmethod
    def parse(cls, raw):
        c = cls(**raw)
        if not all(isinstance(v, str) for v in vars(c).values()):
            raise ValueError("Все поля карточки должны быть строками")
        if not re.fullmatch(r"[a-z0-9_-]{1,80}", c.id) or c.domain not in {"voters","technical"}:
            raise ValueError(f"Неверные id/domain: {c.id}")
        if not c.title.strip() or len(c.title) > 160 or not c.text.strip() or len(c.text) > 2200 or len(c.keywords) > 1000:
            raise ValueError(f"Некорректные поля карточки {c.id}")
        if c.domain == "voters":
            if c.kind not in {"navigation", "excerpt"} or not official_url(c.url):
                raise ValueError(f"Недопустимый источник: {c.id}")
        elif c.kind != "demo" or c.url != "":
            raise ValueError("Техническая база допускает только учебные карточки без URL")
        if date.fromisoformat(c.reviewed) > datetime.now(timezone.utc).date():
            raise ValueError("Дата проверки не может находиться в будущем")
        return c

class KnowledgeBase:
    def __init__(self, db):
        self.path = Path(db)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript("""
                CREATE VIRTUAL TABLE IF NOT EXISTS cards USING fts5(
                  id UNINDEXED, domain UNINDEXED, title, keywords, text,
                  url UNINDEXED, reviewed UNINDEXED, kind UNINDEXED,
                  tokenize='unicode61');
                CREATE TABLE IF NOT EXISTS quota (day TEXT PRIMARY KEY, used INTEGER NOT NULL);
            """)
    def close(self):
        self.db.close()
    def rebuild(self, directory):
        # Сначала полностью проверяем данные, затем атомарно заменяем индекс.
        cards = []
        for f in sorted(Path(directory).glob("*.json")):
            raw = json.loads(f.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, list):
                raise ValueError(f"{f.name}: ожидается массив карточек")
            cards.extend(Card.parse(x) for x in raw)
        if not cards or len({c.id for c in cards}) != len(cards):
            raise ValueError("База пуста либо содержит повторяющиеся ID")
        with self.db:
            self.db.execute("DELETE FROM cards")
            self.db.executemany("INSERT INTO cards VALUES (?,?,?,?,?,?,?,?)",
                                [(c.id,c.domain,c.title,c.keywords,c.text,c.url,c.reviewed,c.kind) for c in cards])
        return len(cards)
    def get(self, id, domain):
        r = self.db.execute("SELECT * FROM cards WHERE id=? AND domain=?", (id,domain)).fetchone()
        return Card(**dict(r)) if r else None
    def search(self, query, domain, limit=3):
        terms = fts_terms(query)
        if not terms:
            return []
        expr = " OR ".join('"' + t + '"*' for t in terms)
        rows = self.db.execute("""SELECT *, bm25(cards, 0, 0, 3, 5, 1, 0, 0, 0) AS rank
             FROM cards WHERE cards MATCH ? AND domain=? ORDER BY rank, id LIMIT ?""",
             (expr, domain, min(max(limit, 1), 5))).fetchall()
        return [Card(**{k:r[k] for k in Card.__dataclass_fields__}) for r in rows]
    def reserve_call(self, limit):
        if limit <= 0:
            return False
        day = datetime.now(timezone.utc).date().isoformat()
        with self.db:
            self.db.execute("DELETE FROM quota WHERE day < ?", (day,))
            self.db.execute("INSERT OR IGNORE INTO quota VALUES (?,0)", (day,))
            result = self.db.execute("UPDATE quota SET used=used+1 WHERE day=? AND used<?", (day,limit))
            return result.rowcount == 1
