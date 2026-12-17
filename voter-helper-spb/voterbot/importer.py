"""Импорт текста только оператором после ручной проверки источника."""
import json
import re
from pathlib import Path
from .kb import Card, official_url

def chunks(text, limit=1500):
    words = text.split()
    block = ""
    for word in words:
        if len(word) > limit:
            raise ValueError("В тексте найден чрезмерно длинный фрагмент")
        if block and len(block) + len(word) + 1 > limit:
            yield block
            block = ""
        block += (" " if block else "") + word
    if block:
        yield block

def import_document(directory, file, id, title, url, reviewed, keywords="", replace=False):
    if not re.fullmatch(r"[a-z0-9_-]{1,60}", id):
        raise ValueError("ID: латинские строчные буквы, цифры, дефис или подчёркивание (до 60)")
    if not official_url(url):
        raise ValueError("Укажите HTTPS-ссылку на поддерживаемый официальный домен")
    source = Path(file)
    if source.suffix.lower() not in {".txt", ".md"} or source.stat().st_size > 250000:
        raise ValueError("Поддерживается UTF-8 TXT/MD до 250 КБ")
    body = source.read_text(encoding="utf-8-sig").strip()
    if not body:
        raise ValueError("Файл пуст")
    parts = list(chunks(body))
    cards = [Card.parse(dict(id=f"doc-{id}-{i:03}",domain="voters",
               title=f"{title} · фрагмент {i}",keywords=keywords,text=part,
               url=url,reviewed=reviewed,kind="excerpt")) for i,part in enumerate(parts,1)]
    output = Path(directory) / f"import-{id}.json"
    if output.exists() and not replace:
        raise ValueError("Документ с таким ID уже существует. Для обновления нужен --replace.")
    # Редактор обязан сверить ВСЕ фрагменты и удалить персональные данные до импорта.
    payload = json.dumps([vars(c) for c in cards],ensure_ascii=False,indent=2)+"\n"
    tmp = output.with_suffix(".tmp")
    tmp.write_text(payload,encoding="utf-8")
    tmp.replace(output)
    return len(cards), output
