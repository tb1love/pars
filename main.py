#!/usr/bin/env python3
"""Точка входа: Telegram Chat & User Parser.

Примеры:
    python main.py chats --type groups
    python main.py users --chat @some_chat --limit 5000 --no-bots
    python main.py users --from-file output/chats.txt --resume
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tgparser",
        description="Парсер чатов и участников Telegram (MTProto, от имени пользователя).",
        epilog="Примеры:\n"
                "  %(prog)s chats --type groups\n"
                "  %(prog)s users --chat @my_chat --limit 5000 --no-bots\n"
                "  %(prog)s users --from-file output/chats.txt --resume\n"
                "  %(prog)s search --keyword 'новости' --type channels\n"
                "  %(prog)s web --chat @durov",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="mode", help="Режим работы")
    sub.required = True

    # Общие флаги
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--delimiter", default=" | ",
                        help="Разделитель колонок (по умолчанию ' | ')")
    common.add_argument("--limit", type=int, default=0,
                        help="Максимум участников на чат (0 = все)")
    common.add_argument("--no-bots", action="store_true",
                        help="Исключить ботов")
    common.add_argument("--no-deleted", action="store_true",
                        help="Исключить удалённые аккаунты")
    common.add_argument("--with-username", action="store_true",
                        help="Только те, у кого есть @username")
    common.add_argument("--active-days", type=int, default=0,
                        help="Только активные последние N дней (0 = отключено)")

    # Режим 1: чаты
    p_chats = sub.add_parser("chats", parents=[common],
                             help="Парсинг списка диалогов аккаунта")
    p_chats.add_argument("--type", default="all",
                         choices=["all", "groups", "channels", "private",
                                  "group", "supergroup"],
                         help="Тип чатов для парсинга")
    p_chats.add_argument("--search", default="",
                         help="Поиск по ключевому слову в названии")
    p_chats.add_argument("--chat-limit", type=int, default=0,
                         help="Максимум чатов за запуск (0 = без лимита)")

    # Режим 2: участники
    p_users = sub.add_parser("users", parents=[common],
                             help="Парсинг участников чатов")
    p_users.add_argument("--chat", action="append", default=[],
                         help="Чат: @username, числовой id или ссылка (можно несколько)")
    p_users.add_argument("--from-file", default="",
                         help="Файл со списком чатов (output/chats.txt)")
    p_users.add_argument("--resume", action="store_true",
                         help="Продолжить с места остановки (data/progress.json)")

    # Режим: поиск — глобальный MTProto-поиск чатов по ключевому слову
    p_search = sub.add_parser("search", parents=[common],
                             help="Глобальный поиск чатов по ключевому слову (MTProto)")
    p_search.add_argument("--keyword", required=True,
                          help="Поисковый запрос (в содержимом сообщений)")
    p_search.add_argument("--type", default="channels",
                         choices=["all", "groups", "channels", "private",
                                  "group", "supergroup"],
                         help="Тип найденных чатов (по умолчанию channels)")
    p_search.add_argument("--chat-limit", type=int, default=0,
                         help="Максимум чатов записать (0 = все)")
    p_search.add_argument("--resume", action="store_true",
                         help="Пропустить ключевое слово из data/progress_search.json")

    # Режим 3: web (t.me-страницы, без MTProto/аккаунта)
    p_web = sub.add_parser("web", parents=[common],
                           help="Парсинг публичных t.me-страниц (без api_id/аккаунта)")
    p_web.add_argument("--chat", action="append", default=[],
                       help="Чат: @username или ссылка t.me (можно несколько)")
    p_web.add_argument("--from-file", default="",
                       help="Файл со списком чатов (output/chats.txt)")
    p_web.add_argument("--resume", action="store_true",
                       help="Продолжить с места остановки (data/progress_web.json)")

    return parser


def _validate_args(args: argparse.Namespace) -> None:
    """Базовая валидация CLI-аргументов."""
    if args.mode in ("users", "web") and not args.chat and not args.from_file:
        print("Ошибка: укажи хотя бы один --chat или --from-file",
              file=sys.stderr)
        sys.exit(1)


async def main_async() -> None:
    """Основная логика (ленивые импорты, чтобы --help работал без .env)."""
    from config import Config
    from parsers import parse_chats, parse_users
    from tg_client import TGClient
    from utils import setup_logging

    parser = build_parser()
    args = parser.parse_args()
    _validate_args(args)

    # Web-режим: не требует api_id/аккаунта/MTProto — работаем с t.me напрямую.
    # Загружаем .env только опционально (паузы и директории); обязательных
    # полей в нём нет.
    if args.mode == "web":
        from web import parse_web

        cfg = Config(optional=True)  # не падает без API_ID/API_HASH/PHONE
        logger = setup_logging(cfg.log_dir)

        logger.info("=" * 60)
        logger.info(f"Запуск: mode=web (t.me)  {datetime.now(timezone.utc)}")
        logger.info("=" * 60)

        chats = [c.strip() for c in args.chat]
        if args.from_file:
            from parsers import _collect_from_file
            chats.extend(_collect_from_file(args.from_file, args.delimiter,
                                            logger))

        # parse_web синхронная (urllib + time.sleep) — запускаем в пуле
        # потоков, чтобы не блокировать event loop
        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(
                None,
                lambda: parse_web(
                    chats,
                    limit=args.limit,
                    delimiter=args.delimiter,
                    min_delay=cfg.min_delay,
                    max_delay=cfg.max_delay,
                    output_dir=cfg.output_dir,
                    data_dir=cfg.data_dir,
                    logger=logger,
                    resume=args.resume,
                ),
            )
        except KeyboardInterrupt:
            logger.info("Прервано пользователем — данные до этого момента сохранены")
        except Exception as e:
            logger.critical(f"Фатальная ошибка: {type(e).__name__}: {e}", exc_info=True)
            sys.exit(1)
        return

    cfg = Config()
    logger = setup_logging(cfg.log_dir)

    logger.info("=" * 60)
    logger.info(f"Запуск: mode={args.mode}  {datetime.now(timezone.utc)}")
    logger.info("=" * 60)

    client_wrapper = TGClient(cfg, logger)
    try:
        client = await client_wrapper.start()

        if args.mode == "chats":
            await parse_chats(
                client,
                chat_type=args.type,
                search=args.search,
                chat_limit=args.chat_limit or cfg.chat_limit,
                delimiter=args.delimiter,
                min_delay=cfg.min_delay,
                max_delay=cfg.max_delay,
                output_dir=cfg.output_dir,
                logger=logger,
            )
        elif args.mode == "search":
            from search import discover_chats
            await discover_chats(
                client,
                keyword=args.keyword,
                chat_type=args.type,
                limit=args.limit,
                chat_limit=args.chat_limit,
                delimiter=args.delimiter,
                min_delay=cfg.min_delay,
                max_delay=cfg.max_delay,
                output_dir=cfg.output_dir,
                data_dir=cfg.data_dir,
                logger=logger,
                resume=args.resume,
            )
        else:
            # --chat и --from-file суммируются
            chats = [c.strip() for c in args.chat]
            if args.from_file:
                from parsers import _collect_from_file
                chats.extend(_collect_from_file(args.from_file, args.delimiter,
                                                logger))

            await parse_users(
                client,
                chats=chats,
                no_bots=args.no_bots,
                no_deleted=args.no_deleted,
                with_username=args.with_username,
                active_days=args.active_days,
                limit=args.limit,
                delimiter=args.delimiter,
                min_delay=cfg.min_delay,
                max_delay=cfg.max_delay,
                output_dir=cfg.output_dir,
                data_dir=cfg.data_dir,
                logger=logger,
                resume=args.resume,
            )
    except KeyboardInterrupt:
        logger.info("Прервано пользователем — данные до этого момента сохранены")
    except Exception as e:
        logger.critical(f"Фатальная ошибка: {type(e).__name__}: {e}", exc_info=True)
        sys.exit(1)
    finally:
        await client_wrapper.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        # Ctrl+C во время авторизации/запуска — выходим чисто
        sys.exit(0)
