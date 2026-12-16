"""SQLite-база спаршенных пользователей — глобальная дедупликация между запусками.

База хранится в data/parsed_users.sqlite3.
При каждом запуске:
  - уже известные user_id загружаются в память Writer;
  - all_users.txt и usernames.txt не дублируют их;
  - новые пользователи добавляются в базу (UPSERT).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class UserDB:
    """Сохраняет всех когда-либо собранных пользователей."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self._uncommitted = 0
        self._create_schema()

    def _create_schema(self) -> None:
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id    INTEGER PRIMARY KEY,
                username   TEXT,
                first_name TEXT,
                last_name  TEXT,
                is_bot     INTEGER DEFAULT 0,
                is_premium INTEGER DEFAULT 0,
                first_seen TEXT,
                last_seen  TEXT,
                chats_count INTEGER DEFAULT 1
            );
        """)
        self.conn.commit()

    # ── загрузка известного ────────────────────────────────────

    def load_known_ids(self) -> set[int]:
        """Все user_id, уже встречавшиеся в предыдущих запусках."""
        rows = self.conn.execute("SELECT user_id FROM users").fetchall()
        return {r[0] for r in rows}

    def load_known_usernames(self) -> set[str]:
        """Все @username из базы (для дедупликации usernames.txt)."""
        rows = self.conn.execute(
            "SELECT username FROM users WHERE username IS NOT NULL AND username != ''"
        ).fetchall()
        return {r[0] for r in rows}

    def known(self, user_id: int) -> bool:
        cur = self.conn.execute(
            "SELECT 1 FROM users WHERE user_id = ?", (user_id,)
        )
        return cur.fetchone() is not None

    # ── запись новых ───────────────────────────────────────────

    def upsert_user(self, user_data: dict) -> None:
        """Добавляет пользователя или обновляет существующий.

        Поля username/имя обновляются только если новые не пустые
        (COALESCE), last_seen всегда обновляется, chats_count растёт.
        """
        now = _now()
        self.conn.execute(
            """INSERT INTO users
                   (user_id, username, first_name, last_name,
                    is_bot, is_premium, first_seen, last_seen, chats_count)
               VALUES (?,?,?,?,?,?,?,?,1)
               ON CONFLICT(user_id) DO UPDATE SET
                   username    = COALESCE(excluded.username,    users.username),
                   first_name  = COALESCE(excluded.first_name,  users.first_name),
                   last_name   = COALESCE(excluded.last_name,   users.last_name),
                   is_bot      = excluded.is_bot,
                   is_premium  = excluded.is_premium,
                   last_seen   = excluded.last_seen,
                   chats_count = users.chats_count + 1
            """,
            (
                user_data["user_id"],
                user_data.get("username") or None,
                user_data.get("first_name") or None,
                user_data.get("last_name") or None,
                int(user_data.get("is_bot") == "yes"),
                int(user_data.get("is_premium") == "yes"),
                now,
                now,
            ),
        )
        self._uncommitted += 1
        if self._uncommitted >= 100:
            self.commit()

    def commit(self) -> None:
        self.conn.commit()
        self._uncommitted = 0

    def count(self) -> int:
        cur = self.conn.execute("SELECT COUNT(*) FROM users")
        return cur.fetchone()[0]

    def close(self) -> None:
        self.commit()
        self.conn.close()
