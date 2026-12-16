"""Telegram MTProto-клиент: подключение, авторизация, сессия."""

from __future__ import annotations

import logging
import sys

from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    PasswordHashInvalidError,
    PhoneCodeEmptyError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)

from config import Config


class TGClient:
    """Обёртка над TelegramClient с авторизацией и сохранением сессии."""

    def __init__(self, cfg: Config, logger: logging.Logger) -> None:
        self.cfg = cfg
        self.logger = logger
        self.client = TelegramClient(
            cfg.session_name,
            cfg.api_id,
            cfg.api_hash,
            # Псевдореалистичные параметры устройства, чтобы не выделяться
            system_version="4.16.30",
            app_version="1.0",
            device_model="Desktop",
            lang_code="ru",
        )

    async def start(self) -> TelegramClient:
        """Запускает клиент, при необходимости проходим авторизацию."""
        await self.client.connect()

        if await self.client.is_user_authorized():
            self.logger.info("Сессия загружена из .session файла — уже авторизован")
            return self.client

        self.logger.info("Начинаем авторизацию…")
        try:
            await self.client.send_code_request(self.cfg.phone)
        except ApiIdInvalidError:
            self.logger.critical(
                "Неверный api_id или api_hash. Проверь значения в .env."
            )
            sys.exit(1)
        except Exception as e:
            self.logger.critical(f"Ошибка отправки кода: {type(e).__name__}: {e}")
            sys.exit(1)

        # Ввод кода из Telegram (циклом — пустой ввод не считаем ошибкой)
        while True:
            code = self._prompt("Введи код из Telegram: ")
            if not code:
                self.logger.warning("Пустой ввод. Введи код заново.")
                continue
            break

        try:
            await self.client.sign_in(self.cfg.phone, code)
        except PhoneCodeEmptyError:
            self.logger.critical("Пустой код. Перезапусти и запроси новый.")
            sys.exit(1)
        except PhoneCodeInvalidError:
            self.logger.critical("Неверный код подтверждения. Перезапусти и попробуй снова.")
            sys.exit(1)
        except PhoneCodeExpiredError:
            self.logger.critical("Код истёк. Перезапусти и запроси новый.")
            sys.exit(1)
        except SessionPasswordNeededError:
            # Включён пароль 2FA
            while True:
                password = self._prompt_hidden("Введи пароль 2FA: ")
                if not password:
                    self.logger.warning("Пустой ввод. Введи пароль заново.")
                    continue
                try:
                    await self.client.sign_in(password=password)
                    break
                except PasswordHashInvalidError:
                    self.logger.warning("Неверный пароль 2FA. Попробуй ещё раз.")
                except Exception as e:
                    self.logger.critical(f"Не удалось завершить 2FA: {type(e).__name__}: {e}")
                    sys.exit(1)

        self.logger.info("Авторизация успешна!")
        return self.client

    async def disconnect(self) -> None:
        """Корректно закрывает соединение."""
        if self.client.is_connected():
            await self.client.disconnect()
            self.logger.info("Сессия закрыта")

    # ── ввод с клавиатуры ────────────────────────────────────────

    @staticmethod
    def _prompt(text: str) -> str:
        """Обычный ввод строки."""
        try:
            return input(text).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            sys.exit(0)

    @staticmethod
    def _prompt_hidden(text: str) -> str:
        """Ввод без отображения символов (для пароля)."""
        try:
            import getpass
            return getpass.getpass(text)
        except (EOFError, KeyboardInterrupt):
            print()
            sys.exit(0)
