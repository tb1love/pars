"""Загрузка и валидация конфигурации из .env."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv


class Config:
    """Глобальный конфиг — все значения берутся из .env."""

    def __init__(self, optional: bool = False) -> None:
        """optional=True: MTProto-поля (API_ID/API_HASH/PHONE) не обязательны
        (web-режим работает без них). Директории и паузы — как обычно."""
        load_dotenv()
        self.optional = optional
        self._load()

    def _load(self) -> None:
        if self.optional:
            self.api_id: int | None = self._get_opt_int("API_ID")
            self.api_hash: str = self._get("API_HASH", "")
            self.phone: str = self._get("PHONE", "")
        else:
            self.api_id = self._require_int("API_ID", positive=True)
            self.api_hash = self._require("API_HASH")
            self.phone = self._require_phone("PHONE")
        self.session_name: str = self._get("SESSION_NAME", "parser_session")
        self.min_delay: float = self._get_float("MIN_DELAY", 1.0)
        self.max_delay: float = self._get_float("MAX_DELAY", 3.0)
        self.chat_limit: int = self._get_int("CHAT_LIMIT", 0)
        self.output_dir: str = self._get("OUTPUT_DIR", "output")
        self.log_dir: str = self._get("LOG_DIR", "logs")
        self.data_dir: str = self._get("DATA_DIR", "data")

        # Валидации диапазонов
        if self.min_delay < 0:
            print("[config] Ошибка: MIN_DELAY не может быть отрицательным.",
                  file=sys.stderr)
            sys.exit(1)
        if self.max_delay < self.min_delay:
            print("[config] Ошибка: MAX_DELAY < MIN_DELAY.",
                  file=sys.stderr)
            sys.exit(1)

        # Пустые директории не допустимы
        for attr, env in (("output_dir", "OUTPUT_DIR"), ("log_dir", "LOG_DIR"),
                          ("data_dir", "DATA_DIR")):
            if not getattr(self, attr):
                print(f"[config] Ошибка: {env} не может быть пустой.",
                      file=sys.stderr)
                sys.exit(1)

        # Создаём директории (data/ появится при открытии БД, но подстрахуемся)
        Path(self.output_dir).mkdir(exist_ok=True)
        Path(self.log_dir).mkdir(exist_ok=True)
        Path(self.data_dir).mkdir(exist_ok=True)

    # ── хелперы ──────────────────────────────────────────────────

    @staticmethod
    def _require(name: str) -> str:
        val = os.getenv(name, "").strip()
        if not val:
            print(f"[config] Ошибка: переменная {name} не задана в .env",
                  file=sys.stderr)
            sys.exit(1)
        return val

    @staticmethod
    def _require_int(name: str, positive: bool = False) -> int:
        raw = os.getenv(name)
        if raw is None:
            print(f"[config] Ошибка: переменная {name} не задана в .env",
                  file=sys.stderr)
            sys.exit(1)
        raw = raw.strip()
        if not raw:
            print(f"[config] Ошибка: переменная {name} пустая.",
                  file=sys.stderr)
            sys.exit(1)
        try:
            val = int(raw)
        except ValueError:
            print(f"[config] Ошибка: {name} должно быть целым числом (получено: {raw!r})",
                  file=sys.stderr)
            sys.exit(1)
        if positive and val <= 0:
            print(f"[config] Ошибка: {name} должно быть положительным числом.",
                  file=sys.stderr)
            sys.exit(1)
        return val

    @staticmethod
    def _require_phone(name: str) -> str:
        val = Config._require(name)
        if not re.match(r'^\+\d{7,15}$', val):
            print(f"[config] Ошибка: {name} должен быть в формате +79001234567 "
                  f"(получено: {val!r})",
                  file=sys.stderr)
            sys.exit(1)
        return val

    @staticmethod
    def _get_opt_int(name: str) -> int | None:
        """Опциональное целое: None, если не задано или не число."""
        raw = os.getenv(name)
        if raw is None or not raw.strip():
            return None
        try:
            return int(raw.strip())
        except ValueError:
            return None

    @staticmethod
    def _get(name: str, default: str) -> str:
        return os.getenv(name, default).strip()

    @staticmethod
    def _get_int(name: str, default: int) -> int:
        raw = os.getenv(name)
        if raw is None:
            return default
        try:
            return int(raw.strip())
        except ValueError:
            return default

    @staticmethod
    def _get_float(name: str, default: float) -> float:
        raw = os.getenv(name)
        if raw is None:
            return default
        try:
            return float(raw.strip())
        except ValueError:
            return default
