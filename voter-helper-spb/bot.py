"""Совместимый простой вход: python bot.py."""
import sys
from voterbot.__main__ import main

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "run"]
    raise SystemExit(main())
