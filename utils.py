"""Утилиты: логирование, задержки, фильтры участников."""

from __future__ import annotations

import asyncio
import logging
import os
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from telethon.errors import (
    ChannelPrivateError,
    ChatAdminRequiredError,
    FloodWaitError,
    UserNotParticipantError,
)


# ──────────────────────────────────────────────────────────────
# Логирование
# ──────────────────────────────────────────────────────────────

def setup_logging(log_dir: str) -> logging.Logger:
    """Настраивает логгер: консоль + файл."""
    os.makedirs(log_dir, exist_ok=True)

    logger = logging.getLogger("tgparser")
    # Корректно закрываем старые хендлеры (без ResourceWarning)
    for h in list(logger.handlers):
        h.close()
        logger.removeHandler(h)
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Файл — всё подряд
    fh = logging.FileHandler(os.path.join(log_dir, "parser.log"), encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    # Консоль — только INFO и выше
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    return logger


# ──────────────────────────────────────────────────────────────
# Задержки (async)
# ──────────────────────────────────────────────────────────────

async def random_delay(lo: float, hi: float, logger: logging.Logger | None = None) -> None:
    """Случайная асинхронная пауза в диапазоне [lo, hi] секунд."""
    d = random.uniform(lo, hi)
    if logger:
        logger.debug(f"Пауза {d:.1f} сек")
    await asyncio.sleep(d)


async def handle_flood(
    err: FloodWaitError,
    logger: logging.Logger,
    prefix: str = "FloodWait",
) -> None:
    """Логирует и ждёт FloodWait."""
    secs = int(err.seconds) + 1
    logger.warning(f"{prefix}: жду {secs} сек (FloodWaitError)")
    await asyncio.sleep(secs)


# ──────────────────────────────────────────────────────────────
# Типы диалогов Telethon
# ──────────────────────────────────────────────────────────────

def dialog_type(entity) -> str:
    """Возвращает человеко-читаемый тип сущности."""
    from telethon.tl.types import Channel, Chat, User

    if isinstance(entity, Channel):
        return "channel" if entity.broadcast else "supergroup"
    if isinstance(entity, Chat):
        return "group"
    if isinstance(entity, User):
        return "private"
    return "unknown"


def type_filter(dialog, type_arg: str) -> bool:
    """Проверяет, подходит ли диалог под фильтр --type."""
    t = dialog_type(dialog.entity)
    if type_arg == "groups":
        return t in ("group", "supergroup")
    if type_arg == "channels":
        return t == "channel"
    if type_arg == "private":
        return t == "private"
    if type_arg == "all":
        return True
    return t == type_arg


# ──────────────────────────────────────────────────────────────
# Фильтры и данные участников
# ──────────────────────────────────────────────────────────────

def is_bot(user) -> bool:
    return bool(getattr(user, "bot", False))


def is_deleted(user) -> bool:
    return bool(getattr(user, "deleted", False))


def has_username(user) -> bool:
    return bool(getattr(user, "username", None))


def is_premium(user) -> bool:
    return bool(getattr(user, "premium", False))


def is_admin(participant) -> bool:
    """True если участник — админ (есть права)."""
    if participant is None:
        return False
    return getattr(participant, "admin_rights", None) is not None


def is_active_within(user, days: int) -> bool:
    """Был ли пользователь онлайн последние N дней."""
    from telethon.tl.types import (
        UserStatusLastMonth,
        UserStatusLastWeek,
        UserStatusOffline,
        UserStatusOnline,
        UserStatusRecently,
    )

    now = datetime.now(timezone.utc)
    status = getattr(user, "status", None)
    if status is None:
        return False

    if isinstance(status, UserStatusOnline):
        return True
    if isinstance(status, UserStatusRecently):
        return True  # за последние сутки
    if isinstance(status, UserStatusLastWeek):
        return days >= 7
    if isinstance(status, UserStatusLastMonth):
        return days >= 30

    if isinstance(status, UserStatusOffline):
        was = status.was_online
        if was is None:
            return False
        if was.tzinfo is None:
            was = was.replace(tzinfo=timezone.utc)
        return (now - was) <= timedelta(days=days)

    return False


def apply_user_filters(
    user,
    participant,
    filters: dict[str, Any],
) -> bool:
    """Применяет все активные фильтры. True — пользователь проходит."""
    if filters.get("no_bots") and is_bot(user):
        return False
    if filters.get("no_deleted") and is_deleted(user):
        return False
    if filters.get("with_username") and not has_username(user):
        return False
    ad = filters.get("active_days")
    if ad and not is_active_within(user, ad):
        return False
    return True


def fmt_status(user) -> str:
    """Форматирует статус пользователя в строку."""
    from telethon.tl.types import (
        UserStatusLastMonth,
        UserStatusLastWeek,
        UserStatusOffline,
        UserStatusOnline,
        UserStatusRecently,
    )

    status = getattr(user, "status", None)
    if status is None:
        return "unknown"
    if isinstance(status, UserStatusOnline):
        return "online"
    if isinstance(status, UserStatusRecently):
        return "last seen recently"
    if isinstance(status, UserStatusLastWeek):
        return "last seen in week"
    if isinstance(status, UserStatusLastMonth):
        return "last seen in month"
    if isinstance(status, UserStatusOffline):
        dt = status.was_online
        if dt:
            return f"offline ({dt.strftime('%Y-%m-%d %H:%M')})"
        return "offline"
    return "unknown"


# ──────────────────────────────────────────────────────────────
# Безопасный вызов Telethon-клиента
# ──────────────────────────────────────────────────────────────

class SkipChat(Exception):
    """Исключение — пропустить текущий чат и пойти дальше."""


async def safe_call(make_coro, logger: logging.Logger, label: str = "",
                    max_flood_retries: int = 3):
    """Выполняет Telethon-запрос с обработкой типичных ошибок.

    Принимает фабрику `make_coro` (вызываемый объект, возвращающий коротину),
    потому что одну и ту же коротину нельзя `await`-нуть повторно.

    - FloodWait: ждёт указанное время и повторяет, до max_flood_retries раз.
    - Ошибки доступа (приватный чат, нет прав, не участник) → SkipChat.
    - Прочие → SkipChat (логгирование без падения скрипта).
    """
    retries = 0
    while True:
        try:
            return await make_coro()
        except FloodWaitError as e:
            retries += 1
            if retries > max_flood_retries:
                logger.error(f"{label}: {retries - 1} FloodWait подряд — пропускаю")
                raise SkipChat()
            await handle_flood(e, logger, prefix=label)
        except (ChannelPrivateError, ChatAdminRequiredError,
                UserNotParticipantError) as e:
            logger.warning(f"{label}: пропуск — {type(e).__name__}")
            raise SkipChat()
        except ValueError as e:
            logger.warning(f"{label}: чат не найден — {e}")
            raise SkipChat()
        except Exception as e:
            logger.error(f"{label}: {type(e).__name__}: {e}")
            raise SkipChat()
