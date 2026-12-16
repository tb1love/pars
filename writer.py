"""Запись результатов в .txt файлы, прогресс-чекпоинты, дедупликация."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

from userdb import UserDB


class Writer:
    """Потоковая запись результатов парсинга в текстовые файлы."""

    def __init__(
        self,
        output_dir: str,
        delimiter: str = " | ",
        db: UserDB | None = None,
        chats_file: str = "chats.txt",
    ) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)
        self.delimiter = delimiter
        self.db = db
        self._files: dict[str, IO] = {}
        self._seen_users: set[tuple[str, int]] = set()  # (chat_id, user_id)
        self._chats_path = self.output_dir / chats_file
        self._all_users_path = self.output_dir / "all_users.txt"
        self._usernames_path = self.output_dir / "usernames.txt"
        self._all_user_ids: set[int] = set()
        self._all_usernames: set[str] = set()

        # Глобальная дедупликация через SQLite-базу:
        # уже собранные ранее пользователи не попадут в all_users.txt
        if db is not None:
            self._all_user_ids |= db.load_known_ids()
            self._all_usernames |= db.load_known_usernames()

    # ── управление файлами ──────────────────────────────────────
    def open_chat_file(self, chat_id: int | str, chat_title: str) -> IO:
        """Открывает файл для записи участников конкретного чата."""
        safe_title = self._safe_filename(chat_title)
        path = self.output_dir / f"{chat_id}_{safe_title}.txt"
        fh = open(path, "w", encoding="utf-8")
        self._write_header(fh,
                           "user_id | username | first_name | last_name | "
                           "is_bot | is_premium | status | is_admin")
        self._files[str(chat_id)] = fh
        return fh

    def close_chat_file(self, chat_id: int | str) -> None:
        fh = self._files.pop(str(chat_id), None)
        if fh and not fh.closed:
            fh.close()

    def close_all(self) -> None:
        for fh in list(self._files.values()):
            if not fh.closed:
                fh.close()
        self._files.clear()
        if self.db is not None:
            self.db.commit()

    # ── запись строк ────────────────────────────────────────────
    def write_user(self, chat_id: int | str, user_data: dict) -> bool:
        """Записывает участника в файл чата.
        Дедупликация внутри чата. Возвращает True, если записал."""
        uid = user_data["user_id"]

        # Дедупликация: только по пер-чат файлу
        key = (str(chat_id), uid)
        if key in self._seen_users:
            return False
        self._seen_users.add(key)

        # Строка — одна и та же и в чат, и в сводный файл
        line = self.delimiter.join(str(user_data.get(k, ""))
                                   for k in (
                                       "user_id", "username", "first_name",
                                       "last_name", "is_bot", "is_premium",
                                       "status", "is_admin",
                                   ))

        # Пер-чат файл (если открыт)
        fh = self._files.get(str(chat_id))
        if fh is not None:
            fh.write(line + "\n")
            fh.flush()

        # В базу — всегда, чтобы следующий запуск знал об этом пользователе
        if self.db is not None:
            self.db.upsert_user(user_data)

        # В сводный файл (дедупликация глобально, включая прошлые запуски)
        if uid not in self._all_user_ids:
            self._all_user_ids.add(uid)
            with open(self._all_users_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

        # В usernames.txt
        uname = user_data.get("username", "")
        if uname and uname not in self._all_usernames:
            self._all_usernames.add(uname)
            with open(self._usernames_path, "a", encoding="utf-8") as f:
                f.write(f"@{uname}\n")

        return True

    def write_footer(self, chat_id: int | str, chat_title: str, count: int) -> None:
        """Записывает строку-итог в конец файла чата."""
        fh = self._files.get(str(chat_id))
        if fh is None or fh.closed:
            return
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        sep = "─" * 60
        fh.write(f"\n{sep}\n")
        fh.write(f"Дата парсинга: {now}\n")
        fh.write(f"Чат: {chat_title}\n")
        fh.write(f"Собрано участников: {count}\n")

    def write_chats_header(self) -> None:
        """Создаёт/очищает файл со списком чатов (по умолчанию chats.txt)."""
        with open(self._chats_path, "w", encoding="utf-8") as f:
            self._write_header(f,
                               "id | title | username | type | participants_count | link")

    def append_chat(self, chat_data: dict) -> None:
        """Дописывает строку чата в файл списка чатов."""
        with open(self._chats_path, "a", encoding="utf-8") as f:
            line = self.delimiter.join(str(chat_data.get(k, ""))
                                       for k in (
                                           "id", "title", "username",
                                           "type", "participants_count", "link",
                                       ))
            f.write(line + "\n")

    def init_all_users(self) -> None:
        """Инициализирует сводные файлы."""
        path = self._all_users_path
        if not path.exists() or path.stat().st_size == 0:
            with open(path, "w", encoding="utf-8") as f:
                self._write_header(f,
                                   "user_id | username | first_name | last_name | "
                                   "is_bot | is_premium | status | is_admin")
        # usernames.txt
        if not self._usernames_path.exists():
            self._usernames_path.write_text("", encoding="utf-8")

    # ── внутреннее ──────────────────────────────────────────────
    def _write_header(self, fh: IO, header: str) -> None:
        fh.write(f"# {header}\n")
        fh.write(f"# Parsed: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n")
        fh.write("#\n")

    @staticmethod
    def _safe_filename(name: str) -> str:
        """Делает строку безопасной для использования в имени файла."""
        name = name.strip()
        for ch in r'\/:*?"<>|':
            name = name.replace(ch, "_")
        return name[:60]  # ограничение длины


# ──────────────────────────────────────────────────────────────
# Прогресс-чекпоинты (JSON)
# ──────────────────────────────────────────────────────────────

class CheckpointManager:
    """Сохраняет / восстанавливает прогресс парсинга."""

    def __init__(self, path: str = "progress.json") -> None:
        self.path = Path(path)

    def load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def save(self, data: dict) -> None:
        try:
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        except OSError as e:
            print(f"[checkpoint] Не удалось сохранить прогресс: {e}")

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()
