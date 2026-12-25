from __future__ import annotations

import sqlite3

import pytest

from src.storage import LEAD_STATUSES, LeadRepository, StorageError


def _add(repo: LeadRepository, **kw):
    base = {"full_name": "Иван Петров", "contact": "+7 900 111-22-33", "service": "Telegram-бот"}
    base.update(kw)
    return repo.create_lead(**base)


def test_schema_wal_and_indexes(repo: LeadRepository, db_path):
    with sqlite3.connect(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        columns = [r[1] for r in conn.execute("PRAGMA table_info(leads)")]
    assert mode.lower() == "wal"
    assert {"idx_leads_status", "idx_leads_created_at"} <= indexes
    assert columns == [
        "id",
        "telegram_user_id",
        "telegram_username",
        "full_name",
        "contact",
        "service",
        "comment",
        "status",
        "created_at",
        "updated_at",
    ]


def test_create_and_get(repo: LeadRepository):
    lead = _add(repo, telegram_user_id=42, telegram_username="ivan", comment="  привет ")
    assert lead.id == 1
    assert lead.status == "new"
    assert lead.comment == "привет"
    assert lead.created_at.endswith("Z")
    assert lead.created_at == lead.updated_at
    assert repo.get_lead(lead.id) == lead
    assert repo.get_lead(999) is None


def test_create_requires_fields(repo: LeadRepository):
    with pytest.raises(StorageError):
        repo.create_lead(full_name=" ", contact="x@y.zz", service="bot")


def test_sql_injection_is_stored_as_data(repo: LeadRepository):
    payload = "Robert'); DROP TABLE leads;--"
    lead = _add(repo, full_name=payload)
    assert repo.get_lead(lead.id).full_name == payload
    assert repo.count_leads() == 1


def test_filter_by_status(repo: LeadRepository):
    a = _add(repo)
    b = _add(repo)
    repo.update_lead_status(b.id, "done")
    assert [x.id for x in repo.list_leads(status="new")] == [a.id]
    assert [x.id for x in repo.list_leads(status="done")] == [b.id]
    assert repo.list_leads(status="archived") == []


def test_invalid_status_rejected(repo: LeadRepository):
    lead = _add(repo)
    with pytest.raises(StorageError):
        repo.update_lead_status(lead.id, "deleted")
    with pytest.raises(StorageError):
        repo.list_leads(status="' OR 1=1 --")
    with pytest.raises(StorageError):
        _add(repo, status="weird")


def test_search(repo: LeadRepository):
    a = _add(repo, full_name="Анна Смирнова", comment="парсер каталога")
    b = _add(repo, full_name="Борис", telegram_username="boris_парсер")
    c = _add(repo, full_name="Вера", contact="vera@example.com", service="Excel")
    ids = {x.id for x in repo.list_leads(search="ПАРСЕР")}
    assert ids == {a.id, b.id}
    assert [x.id for x in repo.list_leads(search="EXAMPLE.COM")] == [c.id]
    assert [x.id for x in repo.list_leads(search="смирнова", status="new")] == [a.id]
    assert repo.list_leads(search="ничего такого") == []


def test_search_escapes_like_wildcards(repo: LeadRepository):
    a = _add(repo, comment="скидка 50% на всё")
    _add(repo, comment="скидка 50 рублей")
    b = _add(repo, comment="snake_case")
    _add(repo, comment="snakeXcase")
    assert [x.id for x in repo.list_leads(search="50%")] == [a.id]
    assert [x.id for x in repo.list_leads(search="e_c")] == [b.id]


def test_pagination_and_order(repo: LeadRepository):
    ids = [_add(repo).id for _ in range(7)]
    page1 = repo.list_leads(limit=3, offset=0)
    page2 = repo.list_leads(limit=3, offset=3)
    page3 = repo.list_leads(limit=3, offset=6)
    got = [x.id for x in page1 + page2 + page3]
    assert got == sorted(ids, reverse=True)
    assert len(page3) == 1
    assert repo.count_leads() == 7


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (501, 0), (10, -1)])
def test_pagination_bounds(repo: LeadRepository, limit, offset):
    with pytest.raises(StorageError):
        repo.list_leads(limit=limit, offset=offset)


def test_update_status(repo: LeadRepository, monkeypatch):
    lead = _add(repo)
    monkeypatch.setattr("src.storage.utc_now_iso", lambda: "2030-01-01T00:00:00Z")
    updated = repo.update_lead_status(lead.id, "in_progress")
    assert updated is not None
    assert updated.status == "in_progress"
    assert updated.updated_at == "2030-01-01T00:00:00Z"
    assert updated.created_at == lead.created_at
    assert repo.update_lead_status(12345, "done") is None


def test_stats(repo: LeadRepository):
    assert repo.get_stats() == {"new": 0, "in_progress": 0, "done": 0, "archived": 0, "total": 0}
    statuses = ["new", "new", "in_progress", "done", "done", "done", "archived"]
    for s in statuses:
        lead = _add(repo)
        repo.update_lead_status(lead.id, s)
    stats = repo.get_stats()
    assert stats == {"new": 2, "in_progress": 1, "done": 3, "archived": 1, "total": 7}
    assert set(LEAD_STATUSES) <= set(stats)


def test_persists_between_connections(repo: LeadRepository, db_path):
    lead = _add(repo)
    assert LeadRepository(db_path).get_lead(lead.id) == lead
