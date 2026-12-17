import argparse
from dataclasses import replace
import logging
import sqlite3
from pathlib import Path
from .config import Config, ROOT
from .kb import KnowledgeBase
from .service import Service
from .telegram import run_polling
from .importer import import_document

def parser():
    p = argparse.ArgumentParser(description="Помощник избирателя")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("run",help="Запустить Telegram")
    sub.add_parser("check",help="Проверить конфигурацию и базу без сети")
    sub.add_parser("reindex",help="Перестроить локальный поисковый индекс")
    ask = sub.add_parser("ask",help="Проверить ответ без Telegram")
    ask.add_argument("question")
    ask.add_argument("--ai",action="store_true",help="Явно разрешить запрос к настроенной модели")
    sub.add_parser("demo",help="Два демонстрационных сценария без сети")
    imp = sub.add_parser("import-doc",help="Импорт подготовленного редактором TXT/MD")
    imp.add_argument("--file",required=True,type=Path)
    imp.add_argument("--id",required=True)
    imp.add_argument("--title",required=True)
    imp.add_argument("--url",required=True)
    imp.add_argument("--reviewed",required=True,help="Реальная дата ручной сверки YYYY-MM-DD")
    imp.add_argument("--keywords",default="")
    imp.add_argument("--confirmed",action="store_true",help="Подтверждаю ручную проверку и отсутствие ПД")
    imp.add_argument("--replace",action="store_true")
    return p

def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parser().parse_args()
    kb = None
    try:
        cfg = Config.load()
        kb = KnowledgeBase(cfg.db_path)
        directory = ROOT / "knowledge"
        if args.command == "import-doc":
            if not args.confirmed:
                raise ValueError("Сверьте документ с официальным источником и удалите ПД, затем добавьте --confirmed.")
            count, path = import_document(directory,args.file,args.id,args.title,args.url,args.reviewed,args.keywords,args.replace)
            print(f"Импортировано фрагментов: {count}; файл: {path.name}")
        n = kb.rebuild(directory)
        if args.command in {"check","reindex","import-doc"}:
            print(f"База загружена: {n} карточек. SQLite FTS5 работает. Режим ИИ: {cfg.ai_provider}.")
            if args.command == "check":
                print("Это локальная проверка; доступность Telegram и моделей не проверялась.")
            return 0
        svc = Service(cfg,kb)
        if args.command == "ask":
            print(svc.query(args.question,use_ai=args.ai,offline=True).text)
        elif args.command == "demo":
            for domain,question in [("voters","Как найти избирательный участок?"),
                                    ("technical","Почему остановился насос Н-12?")]:
                print("\n"+"="*55+"\n"+question+"\n")
                print(Service(replace(cfg, domain=domain,ai_provider="off"),kb).query(question).text)
        elif args.command == "run":
            run_polling(cfg,svc)
        return 0
    except KeyboardInterrupt:
        print("\nБот остановлен.")
        return 0
    except (ValueError,OSError,sqlite3.Error,TypeError) as error:
        # Ошибки локальной конфигурации; не печатаем данные внешних HTTP запросов.
        print(f"Ошибка: {error}")
        return 1
    finally:
        if kb:
            kb.close()

if __name__=="__main__":
    raise SystemExit(main())
