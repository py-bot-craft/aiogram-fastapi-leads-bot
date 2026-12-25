"""Экспорт заявок в CSV (UTF-8 с BOM) и XLSX с защитой от CSV/formula injection."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.storage import Lead

EXPORT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("id", "ID"),
    ("created_at", "Создана (UTC)"),
    ("updated_at", "Обновлена (UTC)"),
    ("status", "Статус"),
    ("full_name", "Имя"),
    ("contact", "Контакт"),
    ("service", "Услуга"),
    ("comment", "Комментарий"),
    ("telegram_user_id", "Telegram ID"),
    ("telegram_username", "Telegram username"),
)

STATUS_LABELS = {
    "new": "Новая",
    "in_progress": "В работе",
    "done": "Выполнена",
    "archived": "В архиве",
}

# Символы, с которых ячейка может быть интерпретирована табличным редактором как формула.
FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")

UTF8_BOM = "\ufeff"


def sanitize_cell(value: object) -> object:
    """Нейтрализует formula injection: текст, начинающийся с = + - @ TAB CR, получает префикс '."""
    if value is None:
        return ""
    if isinstance(value, bool | int | float):
        return value
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r", "\n")) or text.lstrip(
        " \t\r\n"
    ).startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _row_values(lead: Lead) -> list[object]:
    data = lead.to_dict()
    values: list[object] = []
    for field, _ in EXPORT_COLUMNS:
        value = data[field]
        if field == "status":
            value = STATUS_LABELS.get(str(value), str(value))
        values.append(sanitize_cell(value))
    return values


def leads_to_csv(leads: Iterable[Lead]) -> bytes:
    """CSV в UTF-8 с BOM (чтобы Excel корректно открыл кириллицу), разделитель ';'."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow([title for _, title in EXPORT_COLUMNS])
    for lead in leads:
        writer.writerow(_row_values(lead))
    return (UTF8_BOM + buffer.getvalue()).encode("utf-8")


def leads_to_xlsx(leads: Iterable[Lead]) -> bytes:
    """Оформленная книга Excel: закреплённая шапка, автофильтр, автоширина колонок."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Заявки"
    headers = [title for _, title in EXPORT_COLUMNS]
    ws.append(headers)

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="305496")
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    widths = [len(h) for h in headers]
    for lead in leads:
        row = _row_values(lead)
        ws.append(row)
        for idx, value in enumerate(row):
            widths[idx] = max(widths[idx], min(len(str(value)), 60))
            cell = ws.cell(row=ws.max_row, column=idx + 1)
            # Принудительно текстовый тип: строка вида "=..." не станет формулой.
            if isinstance(cell.value, str):
                cell.data_type = "s"
            if idx == 7:
                cell.alignment = Alignment(wrap_text=True, vertical="top")

    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = max(8, width + 3)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws.max_row, 1)}"

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
