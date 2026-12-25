"""Заполняет демо-базу реалистичными заявками: python -m src.seed_demo [--reset].

Telegram-токен не нужен. Путь к базе — DATABASE_PATH (по умолчанию data/leads.db).
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from src.config import get_database_path, load_dotenv_if_present
from src.storage import LeadRepository


# Вымышленные данные для демонстрации.
@dataclass(frozen=True)
class DemoLead:
    telegram_user_id: int
    telegram_username: str | None
    full_name: str
    contact: str
    service: str
    comment: str
    status: str


DEMO_LEADS: list[DemoLead] = [
    DemoLead(
        telegram_user_id=100001,
        telegram_username="anna_smirnova",
        full_name="Анна Смирнова",
        contact="+7 916 123-45-67",
        service="Парсер / сбор данных",
        comment="Нужен парсер каталога товаров конкурента с выгрузкой в Excel.",
        status="new",
    ),
    DemoLead(
        telegram_user_id=100002,
        telegram_username="dmitry_k",
        full_name="Дмитрий Кузнецов",
        contact="@dmitry_k",
        service="Обработка Excel / CSV",
        comment="Объединить прайсы трёх поставщиков и пересчитать цены в рубли.",
        status="in_progress",
    ),
    DemoLead(
        telegram_user_id=100003,
        telegram_username=None,
        full_name="Мария Иванова",
        contact="maria.ivanova@example.com",
        service="Telegram-бот",
        comment="Бот для записи клиентов в салон красоты.",
        status="done",
    ),
    DemoLead(
        telegram_user_id=100004,
        telegram_username="sergey_p",
        full_name="Сергей Петров",
        contact="8 (903) 555-12-34",
        service="API / интеграция",
        comment="Интеграция CRM с Google Таблицами.",
        status="new",
    ),
    DemoLead(
        telegram_user_id=100005,
        telegram_username="olga_lebedeva",
        full_name="Ольга Лебедева",
        contact="+7 926 777-88-99",
        service="Другое",
        comment="",
        status="archived",
    ),
    DemoLead(
        telegram_user_id=100006,
        telegram_username="ivan_sokolov",
        full_name="Иван Соколов",
        contact="@ivan_sokolov",
        service="Парсер / сбор данных",
        comment="Собрать отзывы с маркетплейса за последний месяц.",
        status="in_progress",
    ),
    DemoLead(
        telegram_user_id=100007,
        telegram_username=None,
        full_name="Екатерина Морозова",
        contact="ekaterina@example.org",
        service="Telegram-бот",
        comment="Бот приёма заявок с уведомлением менеджеру.",
        status="new",
    ),
    DemoLead(
        telegram_user_id=100008,
        telegram_username="pavel_n",
        full_name="Павел Новиков",
        contact="+7 999 000-11-22",
        service="Обработка Excel / CSV",
        comment="Автоматический отчёт по продажам из CSV-выгрузок.",
        status="done",
    ),
    DemoLead(
        telegram_user_id=100009,
        telegram_username="test_formula",
        full_name="Тест Экспорта",
        contact="+7 900 000-00-00",
        service="Другое",
        comment='=HYPERLINK("http://example.com","нажмите")',
        status="new",
    ),
    DemoLead(
        telegram_user_id=100010,
        telegram_username="natalia_v",
        full_name="Наталья Волкова",
        contact="@natalia_v",
        service="API / интеграция",
        comment="Выгрузка заказов из интернет-магазина в 1С.",
        status="archived",
    ),
]


def seed(db_path: str | Path, reset: bool = False) -> int:
    """Создаёт схему и добавляет демо-заявки. Возвращает число добавленных строк."""
    path = Path(db_path)
    if reset:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()
    repo = LeadRepository(path)
    repo.init_schema()
    if repo.count_leads() > 0:
        return 0
    added = 0
    for item in DEMO_LEADS:
        lead = repo.create_lead(
            full_name=item.full_name,
            contact=item.contact,
            service=item.service,
            comment=item.comment,
            telegram_user_id=item.telegram_user_id,
            telegram_username=item.telegram_username,
        )
        status = item.status
        if status != "new":
            repo.update_lead_status(lead.id, status)
        added += 1
    return added


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Заполнить демо-базу заявок")
    parser.add_argument("--db", help="путь к SQLite (по умолчанию DATABASE_PATH или data/leads.db)")
    parser.add_argument("--reset", action="store_true", help="удалить базу и создать заново")
    args = parser.parse_args(argv)
    load_dotenv_if_present()
    db_path = Path(args.db) if args.db else get_database_path()
    added = seed(db_path, reset=args.reset)
    repo = LeadRepository(db_path)
    if added:
        print(f"Добавлено демо-заявок: {added}. База: {db_path}")
    else:
        print(
            f"В базе уже есть заявки ({repo.count_leads()}), ничего не добавлено. "
            f"Для пересоздания: --reset. База: {db_path}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
