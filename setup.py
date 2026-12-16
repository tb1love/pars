#!/usr/bin/env python3
"""Интерактивный помощник настройки .env.

Запусти:  python setup.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


BANNER = r"""
╔══════════════════════════════════════════════════════════╗
║          Telegram Parser — интерактивная настройка       ║
╚══════════════════════════════════════════════════════════╝
"""


def ask(prompt: str, default: str = "", *, validate: str = "") -> str:
    """Спрашивает ввод с подсказкой и опциональной валидацией."""
    if default:
        full = f"{prompt} [{default}]: "
    else:
        full = f"{prompt}: "
    while True:
        val = input(full).strip()
        if not val:
            if default:
                return default
            print("  Поле не может быть пустым.")
            continue
        if validate == "api_id":
            if not val.isdigit():
                print("  api_id должен быть числом.")
                continue
        if validate == "phone":
            if not re.match(r'^\+\d{7,15}$', val):
                print("  Формат: +79001234567 (с плюсом, только цифры)")
                continue
        if validate == "float":
            try:
                float(val)
            except ValueError:
                print("  Введите число (например 1.0)")
                continue
        if validate == "int":
            if not val.isdigit():
                print("  Введите целое число")
                continue
        return val


def main() -> None:
    print(BANNER)

    env_path = Path(".env")
    if env_path.exists():
        ans = input("Файл .env уже существует. Перезаписать? [y/N]: ").strip().lower()
        if ans not in ("y", "д", "yes"):
            print("Отменено.")
            sys.exit(0)

    print("\n  1. Получи api_id и api_hash на https://my.telegram.org")
    print("     (раздел «API development tools»)")
    api_id = ask("\nВведи api_id (число)", "", validate="api_id")
    api_hash = ask("Введи api_hash (строка)", "")

    print("\n  2. Номер телефона аккаунта, от имени которого парсим.")
    phone = ask("     В формате +79001234567", "", validate="phone")

    print("\n  3. Дополнительные параметры (Enter = по умолчанию)")

    session = ask("   Имя файла сессии", "parser_session")
    min_d = ask("   Мин. пауза между запросами, сек", "1.0", validate="float")
    max_d = ask("   Макс. пауза между запросами, сек", "3.0", validate="float")
    chat_lim = ask("   Лимит чатов за запуск (0 = без лимита)", "0", validate="int")
    out_dir = ask("   Папка для результатов", "output")
    log_dir = ask("   Папка для логов", "logs")

    # Валидация: max >= min
    if float(max_d) < float(min_d):
        print(f"\nОшибка: MAX_DELAY ({max_d}) < MIN_DELAY ({min_d})", file=sys.stderr)
        sys.exit(1)

    # ── Запись .env ────────────────────────────────────────────
    content = (
        "# Telegram Parser — конфигурация\n"
        "# Сгенерировано setup.py\n\n"
        f"API_ID={api_id}\n"
        f"API_HASH={api_hash}\n"
        f"PHONE={phone}\n"
        f"SESSION_NAME={session}\n"
        f"MIN_DELAY={min_d}\n"
        f"MAX_DELAY={max_d}\n"
        f"CHAT_LIMIT={chat_lim}\n"
        f"OUTPUT_DIR={out_dir}\n"
        f"LOG_DIR={log_dir}\n"
    )

    env_path.write_text(content, encoding="utf-8")

    Path(out_dir).mkdir(exist_ok=True)
    Path(log_dir).mkdir(exist_ok=True)

    gi = Path(".gitignore")
    if not gi.exists():
        gi.write_text(
            "__pycache__/\n*.pyc\n*.pyo\n.venv/\n.env\n*.session\noutput/\nlogs/\ndata/\nprogress.json\n",
            encoding="utf-8",
        )

    print("\n✓ Файл .env создан!")
    print(f"  Расположение: {env_path.resolve()}")
    print("\nЗапускай:")
    print("  python main.py chats --type groups")
    print("  python main.py users --chat @my_chat --no-bots")


if __name__ == "__main__":
    main()
