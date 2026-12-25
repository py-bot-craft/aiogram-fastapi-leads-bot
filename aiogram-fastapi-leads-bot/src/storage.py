"""Слой хранения заявок в SQLite: WAL, только параметризованные запросы."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class LeadStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    ARCHIVED = "archived"


LEAD_STATUSES: tuple[str, ...] = tuple(s.value for s in LeadStatus)

MAX_LIMIT = 500
DEFAULT_LIMIT = 50

_COLUMNS = (
    "id, telegram_user_id, telegram_username, full_name, contact, service, "
    "comment, status, created_at, updated_at"
)

_SELECT_BY_ID = (
    "SELECT " + _COLUMNS + " FROM leads WHERE id = ?"  # nosec B608 - _COLUMNS константа
)
_SELECT_LIST = "SELECT " + _COLUMNS + " FROM leads"  # nosec B608 - _COLUMNS константа
_COUNT_LIST = "SELECT COUNT(*) FROM leads"  # nosec B608 - константа

_SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_user_id INTEGER,
    telegram_username TEXT,
    full_name TEXT NOT NULL,
    contact TEXT NOT NULL,
    service TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'in_progress', 'done', 'archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_leads_created_at ON leads(created_at);
"""


class StorageError(ValueError):
    """Некорректные параметры запроса к хранилищу."""


@dataclass(frozen=True)
class Lead:
    id: int
    telegram_user_id: int | None
    telegram_username: str | None
    full_name: str
    contact: str
    service: str
    comment: str
    status: str
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def utc_now_iso() -> str:
    """Текущее время в ISO 8601 UTC с суффиксом Z."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_status(status: str | LeadStatus) -> str:
    value = str(status.value if isinstance(status, LeadStatus) else status).strip().lower()
    if value not in LEAD_STATUSES:
        raise StorageError(
            f"Недопустимый статус {status!r}. Допустимые: {', '.join(LEAD_STATUSES)}"
        )
    return value


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _row_to_lead(row: sqlite3.Row) -> Lead:
    return Lead(**dict(row))


class LeadRepository:
    """Репозиторий заявок. Каждое соединение включает WAL и foreign_keys."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            # Регистронезависимый поиск и для кириллицы (встроенный lower() знает только ASCII).
            conn.create_function(
                "unicode_lower",
                1,
                lambda v: v.casefold() if isinstance(v, str) else v,
                deterministic=True,
            )
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def create_lead(
        self,
        *,
        full_name: str,
        contact: str,
        service: str,
        comment: str = "",
        telegram_user_id: int | None = None,
        telegram_username: str | None = None,
        status: str | LeadStatus = LeadStatus.NEW,
    ) -> Lead:
        full_name = full_name.strip()
        contact = contact.strip()
        service = service.strip()
        if not full_name or not contact or not service:
            raise StorageError("full_name, contact и service обязательны")
        status_value = normalize_status(status)
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO leads (telegram_user_id, telegram_username, full_name, contact, "
                "service, comment, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    telegram_user_id,
                    telegram_username,
                    full_name,
                    contact,
                    service,
                    (comment or "").strip(" \n"),
                    status_value,
                    now,
                    now,
                ),
            )
            lead_id = int(cur.lastrowid or 0)
            row = conn.execute(
                _SELECT_BY_ID,
                (lead_id,),
            ).fetchone()
        return _row_to_lead(row)

    def get_lead(self, lead_id: int) -> Lead | None:
        with self._connect() as conn:
            row = conn.execute(
                _SELECT_BY_ID,
                (int(lead_id),),
            ).fetchone()
        return _row_to_lead(row) if row else None

    @staticmethod
    def _build_filters(
        status: str | LeadStatus | None, search: str | None
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None and str(status) != "":
            clauses.append("status = ?")
            params.append(normalize_status(status))
        if search and search.strip():
            pattern = f"%{_escape_like(search.strip())}%"
            clauses.append(
                "(unicode_lower(full_name) LIKE unicode_lower(?) ESCAPE '\\' OR unicode_lower(contact) LIKE unicode_lower(?) ESCAPE '\\' "
                "OR unicode_lower(service) LIKE unicode_lower(?) ESCAPE '\\' OR unicode_lower(comment) LIKE unicode_lower(?) ESCAPE '\\' "
                "OR unicode_lower(telegram_username) LIKE unicode_lower(?) ESCAPE '\\')"
            )
            params.extend([pattern] * 5)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, params

    def list_leads(
        self,
        status: str | LeadStatus | None = None,
        search: str | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> list[Lead]:
        limit = int(limit)
        offset = int(offset)
        if limit < 1 or limit > MAX_LIMIT:
            raise StorageError(f"limit должен быть от 1 до {MAX_LIMIT}")
        if offset < 0:
            raise StorageError("offset не может быть отрицательным")
        where, params = self._build_filters(status, search)
        sql = _SELECT_LIST + where + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (*params, limit, offset)).fetchall()
        return [_row_to_lead(r) for r in rows]

    def count_leads(self, status: str | LeadStatus | None = None, search: str | None = None) -> int:
        where, params = self._build_filters(status, search)
        sql = _COUNT_LIST + where
        with self._connect() as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def update_lead_status(self, lead_id: int, status: str | LeadStatus) -> Lead | None:
        status_value = normalize_status(status)
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE leads SET status = ?, updated_at = ? WHERE id = ?",
                (status_value, utc_now_iso(), int(lead_id)),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                _SELECT_BY_ID,
                (int(lead_id),),
            ).fetchone()
        return _row_to_lead(row)

    def get_stats(self) -> dict[str, int]:
        stats = dict.fromkeys(LEAD_STATUSES, 0)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM leads GROUP BY status"
            ).fetchall()
        for row in rows:
            if row["status"] in stats:
                stats[row["status"]] = int(row["cnt"])
        stats["total"] = sum(stats[s] for s in LEAD_STATUSES)
        return stats
