"""MTProto-режим: авто-поиск публичных чатов по ключевому слову.

Работает от имени пользовательского аккаунта (нужны api_id/api_hash и .env).

Механизм — глобальный поиск по содержимому сообщений
(client.iter_messages(None, search=ключ)): Telegram находит публичные
каналы и группы, чьи сообщения содержат ключевое слово, в том числе те, к
которым аккаунт НЕ подключён. Это единственный легальный способ «найти
чаты на тему X» через протокол — напрямую искать публичные каналы по
названию MTProto не умеет.

Важно:
- результат — каналы/группы, чьё *содержимое* совпадает с ключевиком,
  а не просто название. Для подборки «чаты на тему X» это работает
  отлично, т.к. их посты содержат X.
- приватные чаты не попадут в результат.
- выходной файл output/chats_discovered.txt имеет тот же формат, что и
  output/chats.txt, и напрямую подходит для `users --from-file`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from telethon.utils import get_peer_id

from utils import dialog_type, random_delay
from userdb import UserDB
from writer import CheckpointManager, Writer


def _type_matches(entity_type: str, chat_type: str) -> bool:
    """Проверяет, проходит ли тип сущности под фильтр --type."""
    if chat_type in ("groups", "group", "supergroup"):
        return entity_type in ("group", "supergroup")
    if chat_type in ("channels", "channel"):
        return entity_type == "channel"
    if chat_type == "private":
        return entity_type == "private"
    return True  # "all"


def _chat_of(message: Any):
    """Возвращает чат-сущность (Channel/Chat) из найденного сообщения.

    В глобальном поиске Telethon резолвит entities в message.chat; если
    по какой-то причине он пуст, возвращаем None.
    """
    return getattr(message, "chat", None) or getattr(message, "peer", None)


async def discover_chats(
    client,
    *,
    keyword: str,
    chat_type: str = "channels",
    limit: int = 200,
    chat_limit: int = 0,
    delimiter: str = " | ",
    min_delay: float = 1.0,
    max_delay: float = 3.0,
    output_dir: str = "output",
    data_dir: str = "data",
    logger: logging.Logger,
    resume: bool = False,
) -> int:
    """Глобальный поиск чатов по ключевому слову → chats_discovered.txt.

    `limit` — сколько совпавших сообщений просканировать (больше = больше
    уникальных чатов всплывёт); `chat_limit` — максимум уникальных чатов
    записать (0 = все). Возвращает число записанных чатов.
    """
    keyword = (keyword or "").strip()
    if not keyword:
        logger.error("search: пустое ключевое слово. Используй --keyword.")
        return 0

    cp_path = Path(data_dir) / "progress_search.json"
    cp = CheckpointManager(cp_path)
    done_kw: set[str] = set(cp.load().get("done", []))
    if resume and keyword in done_kw:
        logger.info(f"search: '{keyword}' уже собран (чекпоинт) — пропускаю")
        return 0

    db = UserDB(Path(data_dir) / "parsed_users.sqlite3")
    writer = Writer(output_dir, delimiter=delimiter, db=db,
                    chats_file="chats_discovered.txt")
    writer.write_chats_header()
    writer.init_all_users()

    logger.info(
        f"search: глобальный поиск '{keyword}' "
        f"(тип={chat_type}, сканирую до {limit} совпадений)"
    )

    found = 0
    seen: set = set()

    # entity=None → глобальный поиск по публичным чатам, в которых нет
    async for message in client.iter_messages(None, search=keyword,
                                              limit=limit):
        chat = _chat_of(message)
        if chat is None:
            continue

        t = dialog_type(chat)
        if not _type_matches(t, chat_type):
            continue

        marked_id = get_peer_id(chat, add_mark=True)
        if marked_id in seen:
            continue
        seen.add(marked_id)

        username = getattr(chat, "username", "") or ""
        participants = getattr(chat, "participants_count", None)
        link = f"https://t.me/{username}" if username else ""

        writer.append_chat({
            "id": marked_id,
            "title": getattr(chat, "title", None) or username or str(marked_id),
            "username": username,
            "type": t,
            "participants_count": participants or 0,
            "link": link,
        })
        found += 1
        logger.info(
            f"  [{found}] {getattr(chat, 'title', username)} ({t}) — "
            f"{participants or '?'} участников"
        )

        if chat_limit > 0 and found >= chat_limit:
            logger.info(f"search: достигнут лимит {chat_limit} чатов")
            break

        await random_delay(min_delay, max_delay, logger)

    cp.save({"done": list(done_kw | {keyword})})
    writer.close_all()
    db.close()
    logger.info(
        f"search: найдено {found} уникальных чатов → "
        f"{output_dir}/chats_discovered.txt"
    )
    return found
