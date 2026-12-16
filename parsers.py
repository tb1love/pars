"""Ядро парсинга: диалоги и участники чатов."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from telethon.utils import get_peer_id

from utils import (
    SkipChat,
    apply_user_filters,
    dialog_type,
    fmt_status,
    is_admin,
    is_bot,
    is_deleted,
    is_premium,
    random_delay,
    safe_call,
    type_filter,
)
from userdb import UserDB
from writer import CheckpointManager, Writer

# Паттерн для извлечения id из tg://user?id=N
_TG_USER_ID_RE = re.compile(r'id=([-0-9]+)', re.IGNORECASE)


def _normalize_chat_ref(token: str) -> str | int:
    """Приводит чат-референс (из CLI или chats.txt) к виду, который понимает
    client.get_entity. get_entity НЕ принимает URL, поэтому ссылки разбираем.

    - https://t.me/NAME / t.me/+INVITE → NAME (username или invite-link)
    - https://t.me/c/ID[/TOPIC]        → ID (числовой id канала)
    - tg://user?id=N                    → N (int)
    - @username                         → как есть
    - -100... / 123                     → int (marked id)
    - прочее                            → строка как есть
    """
    token = token.strip()
    if not token:
        return token

    low = token.lower()
    if low.startswith(("https://t.me/", "http://t.me/", "t.me/")):
        path = token.split("t.me/", 1)[1].split("?", 1)[0].split(" ", 1)[0]
        if path.startswith("c/"):
            num = path.split("/")[1]
            return int(num) if num.isdigit() else path
        return path  # username или +invite

    if low.startswith("tg://"):
        m = _TG_USER_ID_RE.search(token)
        if m:
            return int(m.group(1))
        return token

    if token.startswith("@"):
        return token

    if token.lstrip("-").isdigit():
        return int(token)

    return token


# ──────────────────────────────────────────────────────────────
# Парсинг диалогов (режим 1)
# ──────────────────────────────────────────────────────────────

async def parse_chats(
    client,
    *,
    chat_type: str = "all",
    search: str = "",
    chat_limit: int = 0,
    delimiter: str = " | ",
    min_delay: float,
    max_delay: float,
    output_dir: str = "output",
    logger: logging.Logger,
) -> None:
    """Собирает все диалоги аккаунта и сохраняет в <output_dir>/chats.txt."""
    writer = Writer(output_dir, delimiter=delimiter)
    writer.write_chats_header()
    writer.init_all_users()

    logger.info("Запрашиваю список диалогов…")

    count = 0
    async for dialog in client.iter_dialogs():
        if chat_limit > 0 and count >= chat_limit:
            break

        if not type_filter(dialog, chat_type):
            continue

        if search and search.lower() not in dialog.title.lower():
            continue

        entity = dialog.entity
        t = dialog_type(entity)
        username = getattr(entity, "username", "") or ""
        participants = getattr(entity, "participants_count", None)
        link = f"https://t.me/{username}" if username else ""
        if not link and t == "private":
            link = f"tg://user?id={entity.id}"

        # Маркированный peer id (-100N для каналов, -N для групп, N для юзеров) —
        # get_entity принимает его как точный id без обращения к кэшу.
        marked_id = get_peer_id(entity, add_mark=True)

        writer.append_chat({
            "id": marked_id,
            "title": dialog.title,
            "username": username,
            "type": t,
            "participants_count": participants or 0,
            "link": link,
        })
        count += 1
        logger.info(
            f"  [{count}] {dialog.title} ({t}) — "
            f"{participants or '?'} участников"
        )
        await random_delay(min_delay, max_delay, logger)

    logger.info(f"Готово! Найдено чатов: {count} → {output_dir}/chats.txt")


# ──────────────────────────────────────────────────────────────
# Парсинг участников (режим 2)
# ──────────────────────────────────────────────────────────────

def _user_data(user, participant) -> dict[str, Any]:
    """Собирает словарь с полями пользователя для записи."""
    return {
        "user_id": user.id,
        "username": getattr(user, "username", "") or "",
        "first_name": getattr(user, "first_name", "") or "",
        "last_name": getattr(user, "last_name", "") or "",
        "is_bot": "yes" if is_bot(user) else "no",
        "is_premium": "yes" if is_premium(user) else "no",
        "status": fmt_status(user),
        "is_admin": "yes" if is_admin(participant) else "no",
    }


def _collect_from_file(
    filepath: str,
    delimiter: str,
    logger: logging.Logger,
) -> list[str | int]:
    """Читает список чатов из файла chats.txt.

    Формат строк (по порядку): id | title | username | type | participants_count | link
    Возвращает идентификаторы, которые понимает client.get_entity.
    Учитывает разделитель из --delimiter. Дедупликация по нормализованному ключу.
    """
    chats: list[str | int] = []
    seen: set[str | int] = set()

    def _add(ref) -> None:
        # Приоритет: @username → точный id (без сетевого резолва)
        norm = _normalize_chat_ref(ref)
        if norm not in seen:
            seen.add(norm)
            chats.append(norm)

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = [p.strip() for p in line.split(delimiter)]
                if len(parts) < 2:
                    # Одна строка без разделителя — токен для get_entity
                    _add(line)
                    continue

                raw_id = parts[0]
                username = parts[2] if len(parts) > 2 else ""
                link = parts[5] if len(parts) > 5 else ""

                # Приоритет: @username → точный marked-id (без сети) → ссылка.
                # marked-id в колонке 0 round-trip через get_entity(int) без запроса.
                if username:
                    _add(f"@{username}")
                elif raw_id.lstrip("-").isdigit():
                    _add(raw_id)      # _normalize_chat_ref приведёт к int
                elif link:
                    _add(link)
                else:
                    logger.warning(f"Не удалось разобрать строку: {line}")
    except FileNotFoundError:
        logger.error(f"Файл не найден: {filepath}")
    return chats


def _is_hidden_deleted(user) -> bool:
    """True если это «пустышка», которую возвращает API при скрытом списке участников."""
    return getattr(user, "first_name", "") == "Deleted Account"


async def parse_users(
    client,
    *,
    chats: list[str | int],
    no_bots: bool = False,
    no_deleted: bool = False,
    with_username: bool = False,
    active_days: int = 0,
    limit: int = 0,
    delimiter: str = " | ",
    min_delay: float,
    max_delay: float,
    output_dir: str = "output",
    data_dir: str = "data",
    logger: logging.Logger,
    resume: bool = False,
) -> None:
    """Собирает участников указанных чатов."""

    if not chats:
        logger.error("Не заданы чаты. Используй --chat или --from-file.")
        return

    # Базу спаршенных — для глобальной дедупликации между запусками
    db_path = Path(data_dir) / "parsed_users.sqlite3"
    cp_path = Path(data_dir) / "progress.json"

    db = UserDB(db_path)
    known_total = db.count()
    logger.info(
        f"База пользователей: {db_path} (известно {known_total})"
    )

    writer = Writer(output_dir, delimiter=delimiter, db=db)
    writer.init_all_users()

    cp = CheckpointManager(cp_path)
    done_chats: set[str] = set(cp.load().get("done", []))

    try:
        await _parse_users_loop(
            client,
            chats=chats,
            resume=resume,
            no_bots=no_bots,
            no_deleted=no_deleted,
            with_username=with_username,
            active_days=active_days,
            limit=limit,
            writer=writer,
            cp=cp,
            done_chats=done_chats,
            min_delay=min_delay,
            max_delay=max_delay,
            output_dir=output_dir,
            logger=logger,
        )
    finally:
        writer.close_all()
        new_total = db.count()
        db.close()
        logger.info(
            f"База пользователей: +{new_total - known_total} новых, "
            f"всего {new_total} → {db_path}"
        )


async def _parse_users_loop(
    client,
    *,
    chats: list[str | int],
    resume: bool,
    no_bots: bool,
    no_deleted: bool,
    with_username: bool,
    active_days: int,
    limit: int,
    writer: Writer,
    cp: CheckpointManager,
    done_chats: set[str],
    min_delay: float,
    max_delay: float,
    output_dir: str,
    logger: logging.Logger,
) -> None:
    """Цикл по чатам (вынесен для аккуратного finally с закрытием базы)."""
    total_all = 0

    for chat_spec in chats:
        chat_key = str(chat_spec)
        if resume and chat_key in done_chats:
            logger.info(f"Пропускаю (чекпоинт): {chat_spec}")
            continue

        # Получаем entity
        try:
            entity = await safe_call(
                lambda cs=chat_spec: client.get_entity(cs),
                logger,
                label=str(chat_spec),
            )
        except SkipChat:
            continue

        chat_id = entity.id
        chat_title = getattr(entity, "title", None) or f"chat_{chat_id}"
        t = dialog_type(entity)

        logger.info(f"Парсим: {chat_title} (id={chat_id}, type={t})")

        writer.open_chat_file(chat_id, chat_title)
        collected = 0
        hidden_warned = False

        filters = {
            "no_bots": no_bots,
            "no_deleted": no_deleted,
            "with_username": with_username,
            "active_days": active_days if active_days > 0 else None,
        }

        try:
            participants_iter = client.iter_participants(
                entity,
                limit=limit if limit > 0 else None,
            )

            from tqdm import tqdm

            pbar = tqdm(
                total=limit if limit else None,
                desc=chat_title[:30],
                unit="usr",
            )

            async for item in participants_iter:
                # iter_participants отдаёт User с доп. атрибутом .participant
                # (обёртка ChannelParticipant/ChatParticipant, несёт права админа)
                user = getattr(item, "user", item)
                participant = getattr(item, "participant", None)

                # Если участники скрыты — получим пустых Deleted Account
                if _is_hidden_deleted(user):
                    if not hidden_warned:
                        logger.warning(
                            f"'{chat_title}': участники скрыты администраторами — "
                            f"API возвращает ограниченный набор"
                        )
                        hidden_warned = True

                if not apply_user_filters(user, participant, filters):
                    continue

                ud = _user_data(user, participant)
                if writer.write_user(chat_id, ud):
                    collected += 1
                    pbar.update(1)

                # Периодическая пауза каждые 50 пользователей
                if collected % 50 == 0:
                    await random_delay(min_delay, max_delay, logger)

            pbar.close()

        except Exception as e:
            # FloodWait внутри iter_participants уже обрабатывается
            # на клиентском уровне Telethon (повторные запросы); сюда
            # попадают сетевые/прочие ошибки
            logger.error(f"Ошибка при парсинге '{chat_title}': {type(e).__name__}: {e}")

        writer.write_footer(chat_id, chat_title, collected)
        writer.close_chat_file(chat_id)
        total_all += collected

        # Чекпоинт
        done_chats.add(chat_key)
        cp.save({"done": list(done_chats)})

        logger.info(f"  → {collected} участников собрано")
        await random_delay(min_delay, max_delay, logger)

    logger.info(f"Готово! Всего собрано: {total_all} → {output_dir}/all_users.txt")
