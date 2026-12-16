"""Web-режим: парсинг публичных t.me-страниц без MTProto и без аккаунта.

Не требует api_id/api_hash, телефона и .env. Загружает открытую страницу
https://t.me/<username> (urllib из стандартной библиотеки) и извлекает:

- информацию о чате: название, описание, число подписчиков/участников, тип;
- авторов последних ~20 постов из превью: ссылки вида tg://user?id=N.

Ограничения (задаёт сам t.me, обойти нельзя):
- доступны только public-чаты с @username (invite-ссылки t.me/+… тоже
  работают — они редиректят на страницу);
- приватные каналы, числовой raw id (t.me/c/…) и скрытые участники
  недоступны;
- точный marked id чата из веб-страницы не извлекается — в колонке
  «id» файла chats_web.txt стоит 0;
- из превью видны только авторы последних ~20 сообщений, а не все участники.
"""

from __future__ import annotations

import html as _html
import logging
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from userdb import UserDB
from writer import CheckpointManager, Writer

# Браузерный User-Agent: t.me отдаёт публичные страницы и не-браузерам,
# но с браузерным UA стабильнее.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# ── паттерны разбора HTML ─────────────────────────────────────
_TITLE_RE = re.compile(r'<div class="tgme_page_title">(?P<t>.*?)</div>', re.S)
_OG_TITLE_RE = re.compile(r'<meta property="og:title" content="(?P<t>[^"]*)"', re.S)
_OG_DESC_RE = re.compile(r'<meta property="og:description" content="(?P<d>[^"]*)"', re.S)
# Блок-счётчики: <div class="counter_value">12345</div>
#              <div class="counter_type">Subscribers</div>
_COUNTER_RE = re.compile(
    r'counter_value">(?P<v>[\d  ]+?)</div>\s*'
    r'<div class="counter_type">(?P<k>Subscribers|Members|Posts)',
    re.I,
)
# Подзаголовок: «12345 subscribers» / «1234 members, 56 online»
_EXTRA_RE = re.compile(
    r'<div class="tgme_page_extra">\s*(?P<n>[\d  ]+?)\s*(?P<k>subscribers|members)',
    re.I,
)
# Авторы сообщений в превью постов: <a href="tg://user?id=123">@name</a>
_AUTHOR_RE = re.compile(
    r'href="tg://user\?id=(?P<id>-?\d+)"[^>]*>\s*(?P<name>[^<]*)'
)


@dataclass
class WebChatInfo:
    """Извлечённые из t.me-страницы данные о чате и его авторах."""

    username: str
    title: str = ""
    type: str = "unknown"  # channel | group | private | unknown
    participants_count: int = 0
    description: str = ""
    authors: list[tuple[int, str]] = field(default_factory=list)  # (user_id, имя/@username)


# ──────────────────────────────────────────────────────────────
# Нормализация референсов
# ──────────────────────────────────────────────────────────────

def normalize_to_username(
    token: "str | int",
    logger: logging.Logger | None = None,
) -> str | None:
    """Приводит референс (@username / ссылку / имя) к username для t.me/<name>.

    Поддерживает: @name, name, https://t.me/name, t.me/+INVITE,
    tg://resolve?domain=name. Числовые id и tg://user?id=N веб-режим
    не может разрешить — возвращает None с предупреждением.
    Принимает и int (маркированные id из --from-file).
    """
    t = str(token).strip()
    if not t:
        return None

    low = t.lower()

    if low.startswith(("https://", "http://", "t.me/", "telegram.me/")):
        path = re.sub(r'^.*?(?:t\.me|telegram\.me)/', '', t, flags=re.I)
        path = path.split('?')[0].split('#')[0]
        if path.lstrip('/').split('/')[0] == "c":
            if logger:
                logger.warning(
                    f"[web] {t!r}: числовой raw id канала (t.me/c/…) не "
                    f"доступен в веб-режиме — нужен @username"
                )
            return None
        name = path.strip('/').split('/')[0].lstrip('@')
        return name or None

    if low.startswith("tg://resolve"):
        m = re.search(r'domain=([+\w.-]+)', t, re.I)
        if m:
            return m.group(1).lstrip('@')
        return None

    if low.startswith("tg://") or t.lstrip('-').isdigit():
        if logger:
            logger.warning(
                f"[web] {t!r}: числовой id / tg://ссылка не подходит для "
                f"веб-режима — нужен @username или ссылка t.me"
            )
        return None

    # @username или голое имя
    return t.lstrip('@')


# ──────────────────────────────────────────────────────────────
# Загрузка страницы
# ──────────────────────────────────────────────────────────────

def fetch_page(
    username: str,
    timeout: float = 20.0,
    retries: int = 2,
    logger: logging.Logger | None = None,
) -> str | None:
    """Гетит HTML-страницу t.me/<username>. None — страница не найдена/ошибка."""
    url = f"https://t.me/{quote(username, safe='+-@')}"
    last_err: Exception | None = None

    for attempt in range(retries + 1):
        try:
            req = Request(url, headers={
                "User-Agent": _UA,
                "Accept-Language": "ru,en;q=0.8",
            })
            with urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except HTTPError as e:
            if e.code == 404:
                if logger:
                    logger.warning(f"[web] {username}: страница не найдена (404)")
                return None
            last_err = e
        except (URLError, TimeoutError, OSError) as e:
            last_err = e

        if attempt < retries:
            if logger:
                logger.warning(
                    f"[web] {username}: ошибка ({type(last_err).__name__}), "
                    f"повтор {attempt + 1}/{retries}"
                )
            time.sleep(random.uniform(1.0, 2.0))

    if logger:
        logger.error(f"[web] {username}: не удалось загрузить: {last_err}")
    return None


# ──────────────────────────────────────────────────────────────
# Разбор HTML
# ──────────────────────────────────────────────────────────────

def _clean_number(raw: str) -> int:
    """«1 234 567» / «1 234» → 1234567."""
    digits = re.sub(r'\D', '', raw)
    return int(digits) if digits else 0


def parse_page(html_text: str, username: str) -> WebChatInfo:
    """Извлекает информацию о чате и авторов постов из HTML t.me-страницы."""
    info = WebChatInfo(username=username)

    # Заголовок
    m = _TITLE_RE.search(html_text) or _OG_TITLE_RE.search(html_text)
    if m:
        info.title = _html.unescape(m.group(1).strip())

    # Описание — og:description (чистый текст, без вложенных тегов)
    m = _OG_DESC_RE.search(html_text)
    if m:
        info.description = _html.unescape(m.group("d")).strip()

    # Число участников: сначала счётчики, потом подзаголовок tgme_page_extra
    counter_type = ""
    for m in _COUNTER_RE.finditer(html_text):
        key = m.group("k").lower()
        if key in ("subscribers", "members"):
            info.participants_count = _clean_number(m.group("v"))
            counter_type = key
            break
    if not counter_type:
        m = _EXTRA_RE.search(html_text)
        if m:
            info.participants_count = _clean_number(m.group("n"))
            counter_type = m.group("k").lower()

    # Тип чата
    if counter_type == "subscribers":
        info.type = "channel"
    elif counter_type == "members":
        info.type = "group"  # веб не различает группу и супергруппу
    else:
        low = html_text.lower()
        if any(k in low for k in ("last seen", "added to contacts", "add to contacts",
                                  "add contact")):
            info.type = "private"
        else:
            info.type = "unknown"

    # Авторы сообщений из превью постов
    self_names = {n.lower() for n in (username, info.title) if n}
    seen: set[int] = set()
    for m in _AUTHOR_RE.finditer(html_text):
        uid = int(m.group("id"))
        name = _html.unescape(m.group("name").strip())
        # В канале «автор» поста — сам канал: не смешиваем его с участниками
        if info.type == "channel" and name.lower().lstrip("@") in self_names:
            continue
        if uid in seen:
            continue
        seen.add(uid)
        info.authors.append((uid, name))

    return info


# ──────────────────────────────────────────────────────────────
# Основные функции режима
# ──────────────────────────────────────────────────────────────

def _pause(lo: float, hi: float, logger: logging.Logger) -> None:
    """Синхронная пауза (web-режим не асинхронный)."""
    d = random.uniform(lo, hi)
    logger.debug(f"[web] Пауза {d:.1f} сек")
    time.sleep(d)


def parse_web(
    chats: list[str],
    *,
    limit: int = 0,
    delimiter: str = " | ",
    min_delay: float = 1.0,
    max_delay: float = 3.0,
    output_dir: str = "output",
    data_dir: str = "data",
    logger: logging.Logger,
    resume: bool = False,
) -> None:
    """Web-режим: обходит t.me-страницы чатов из списка и собирает:

    - строки чатов → <output_dir>/chats_web.txt (формат совместим с
      `users --from-file`, но id=0 — web не даёт точный id);
    - авторов последних постов → per-chat файл + all_users.txt + SQLite-база
      (общая дедупликация с MTProto-режимом).

    Синхронная: сетевые запросы через urllib, паузы через time.sleep.
    """
    if not chats:
        logger.error("[web] Не заданы чаты. Используй --chat или --from-file.")
        return

    db_path = Path(data_dir) / "parsed_users.sqlite3"
    cp_path = Path(data_dir) / "progress_web.json"

    db = UserDB(db_path)
    known_total = db.count()
    logger.info(f"[web] База пользователей: {db_path} (известно {known_total})")

    writer = Writer(output_dir, delimiter=delimiter, db=db,
                   chats_file="chats_web.txt")
    writer.init_all_users()

    cp = CheckpointManager(cp_path)
    done_chats: set[str] = set(cp.load().get("done", []))

    # Дедупликация референсов по username (регистр не важен)
    ordered: list[str] = []
    seen_names: set[str] = set()
    for ref in chats:
        username = normalize_to_username(ref, logger)
        if username is None:
            continue
        key = username.lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        ordered.append(username)

    total_all = 0
    total_chats = 0

    for username in ordered:
        if resume and username in done_chats:
            logger.info(f"[web] Пропускаю (чекпоинт): {username}")
            continue

        html_text = fetch_page(username, logger=logger)
        if html_text is None:
            logger.warning(f"[web] '{username}': не удалось получить страницу — пропускаю")
            continue

        info = parse_page(html_text, username)

        if not info.title and not info.authors:
            logger.warning(
                f"[web] '{username}': страница пуста — чат, вероятно, "
                f"приватный или не существует"
            )
            continue

        # Строка чата
        writer.append_chat({
            "id": 0,
            "title": info.title,
            "username": username,
            "type": info.type,
            "participants_count": info.participants_count,
            "link": f"https://t.me/{username}",
        })
        total_chats += 1
        logger.info(
            f"[web] [{total_chats}] {info.title or username} ({info.type}) — "
            f"{info.participants_count or '?'} участников, "
            f"авторов в превью: {len(info.authors)}"
        )

        # Авторы постов → участники
        authors = info.authors[:limit] if limit > 0 else info.authors
        writer.open_chat_file(username, info.title or username)
        collected = 0
        for uid, name in authors:
            if name.startswith("@"):
                uname, fname = name.lstrip("@"), ""
            else:
                uname, fname = "", name
            ud = {
                "user_id": uid,
                "username": uname,
                "first_name": fname,
                "last_name": "",
                "is_bot": "",       # в web-режиме неизвестно
                "is_premium": "",
                "status": "unknown",
                "is_admin": "",
            }
            if writer.write_user(username, ud):
                collected += 1

        writer.write_footer(username, info.title or username, collected)
        writer.close_chat_file(username)
        total_all += collected

        # Чекпоинт
        done_chats.add(username)
        cp.save({"done": list(done_chats)})

        logger.info(f"[web]   → {collected} пользователей из превью")
        _pause(min_delay, max_delay, logger)

    writer.close_all()
    new_total = db.count()
    db.close()

    logger.info(
        f"[web] Готово! Чатов: {total_chats} → {output_dir}/chats_web.txt, "
        f"пользователей: {total_all} → {output_dir}/all_users.txt"
    )
    logger.info(f"[web] База пользователей: +{new_total - known_total} новых, "
                f"всего {new_total} → {db_path}")
