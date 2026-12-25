"""Конфигурация из переменных окружения (секреты никогда не хранятся в коде)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATABASE_PATH = "data/leads.db"


class ConfigError(RuntimeError):
    """Обязательная настройка отсутствует или некорректна (fail-closed)."""


def load_dotenv_if_present(path: str | Path = ".env") -> None:
    """Подхватывает .env, если установлен python-dotenv; иначе — только переменные окружения."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dotenv необязателен
        return
    if Path(path).is_file():
        load_dotenv(path, override=False)


def get_database_path() -> Path:
    """Путь к SQLite-базе (DATABASE_PATH, по умолчанию data/leads.db)."""
    raw = os.environ.get("DATABASE_PATH", "").strip() or DEFAULT_DATABASE_PATH
    return Path(raw)


def get_bot_token() -> str:
    """Токен бота из BOT_TOKEN. Бросает ConfigError, если он не задан (fail-closed)."""
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token or token == "your_telegram_bot_token_here":
        raise ConfigError(
            "BOT_TOKEN не задан. Укажите токен бота в переменной окружения BOT_TOKEN "
            "(см. .env.example)."
        )
    return token


def get_admin_api_key() -> str:
    """ADMIN_API_KEY из окружения; пустая строка означает «ключ не настроен»."""
    key = os.environ.get("ADMIN_API_KEY", "").strip()
    if key == "change_me_to_long_random_key":
        return ""
    return key


@dataclass(frozen=True)
class Settings:
    database_path: Path
    admin_api_key: str


def get_settings() -> Settings:
    return Settings(database_path=get_database_path(), admin_api_key=get_admin_api_key())
