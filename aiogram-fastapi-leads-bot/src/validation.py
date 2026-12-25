"""Проверка и нормализация пользовательского ввода в боте (чистые функции, легко тестируются)."""

from __future__ import annotations

import re
from dataclasses import dataclass

NAME_MIN, NAME_MAX = 2, 80
CONTACT_MIN, CONTACT_MAX = 3, 100
COMMENT_MAX = 1000

SERVICES: dict[str, str] = {
    "parser": "Парсер / сбор данных",
    "excel": "Обработка Excel / CSV",
    "bot": "Telegram-бот",
    "api": "API / интеграция",
    "other": "Другое",
}

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACES_RE = re.compile(r"[ \t]+")
_NAME_RE = re.compile(r"^[\w\s.'’-]+$", re.UNICODE)
_PHONE_RE = re.compile(r"^\+?[\d\s()\-]{7,20}$")
_USERNAME_RE = re.compile(r"^@?[A-Za-z][A-Za-z0-9_]{4,31}$")
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    value: str = ""
    error: str = ""


def clean_text(text: str | None) -> str:
    """Убирает управляющие символы и схлопывает пробелы/переводы строк."""
    if not text:
        return ""
    text = _CONTROL_RE.sub("", text)
    lines = [_SPACES_RE.sub(" ", line).strip() for line in text.replace("\r", "\n").split("\n")]
    return "\n".join(line for line in lines if line).strip()


def validate_name(text: str | None) -> ValidationResult:
    value = clean_text(text).replace("\n", " ")
    if len(value) < NAME_MIN:
        return ValidationResult(False, error=f"Имя слишком короткое (минимум {NAME_MIN} символа).")
    if len(value) > NAME_MAX:
        return ValidationResult(False, error=f"Имя слишком длинное (максимум {NAME_MAX} символов).")
    if not _NAME_RE.match(value) or not any(ch.isalpha() for ch in value):
        return ValidationResult(False, error="Имя может содержать только буквы, пробелы и дефис.")
    return ValidationResult(True, value=value)


def validate_contact(text: str | None) -> ValidationResult:
    value = clean_text(text).replace("\n", " ")
    if len(value) < CONTACT_MIN or len(value) > CONTACT_MAX:
        return ValidationResult(
            False,
            error=f"Контакт должен быть от {CONTACT_MIN} до {CONTACT_MAX} символов.",
        )
    if _PHONE_RE.match(value):
        digits = sum(ch.isdigit() for ch in value)
        if digits < 7:
            return ValidationResult(False, error="В номере телефона слишком мало цифр.")
        return ValidationResult(True, value=value)
    if _EMAIL_RE.match(value):
        return ValidationResult(True, value=value.lower())
    if _USERNAME_RE.match(value):
        return ValidationResult(True, value="@" + value.lstrip("@"))
    return ValidationResult(
        False,
        error="Не похоже на контакт. Укажите телефон (+7 900 123-45-67), "
        "Telegram (@username) или email.",
    )


def validate_comment(text: str | None) -> ValidationResult:
    value = clean_text(text)
    if value in {"-", "/skip"}:
        value = ""
    if len(value) > COMMENT_MAX:
        return ValidationResult(
            False, error=f"Комментарий слишком длинный (максимум {COMMENT_MAX} символов)."
        )
    return ValidationResult(True, value=value)


def validate_service(code: str | None) -> ValidationResult:
    value = (code or "").strip().lower()
    if value not in SERVICES:
        return ValidationResult(False, error="Выберите услугу кнопкой из списка.")
    return ValidationResult(True, value=value)
