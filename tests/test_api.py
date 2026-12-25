from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook

from src.seed_demo import seed
from src.storage import LeadRepository


@pytest.fixture
def seeded(api_env, repo: LeadRepository) -> LeadRepository:
    seed(api_env)
    return repo


def test_health_public_no_secrets(client, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "super-secret-value")
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert "super-secret-value" not in r.text


PROTECTED = [
    ("GET", "/api/leads"),
    ("GET", "/api/leads/stats"),
    ("GET", "/api/leads/1"),
    ("PATCH", "/api/leads/1/status"),
    ("GET", "/api/leads/export.csv"),
    ("GET", "/api/leads/export.xlsx"),
]


@pytest.mark.parametrize(("method", "url"), PROTECTED)
def test_missing_key_401(client, method, url):
    r = client.request(method, url, json={"status": "done"})
    assert r.status_code == 401


@pytest.mark.parametrize(("method", "url"), PROTECTED)
def test_wrong_key_401(client, method, url):
    r = client.request(method, url, headers={"X-API-Key": "wrong"}, json={"status": "done"})
    assert r.status_code == 401


@pytest.mark.parametrize("configured", [None, "", "   ", "change_me_to_long_random_key"])
@pytest.mark.parametrize(("method", "url"), PROTECTED)
def test_unset_admin_key_fail_closed(client, monkeypatch, configured, method, url):
    if configured is None:
        monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ADMIN_API_KEY", configured)
    for headers in ({}, {"X-API-Key": ""}, {"X-API-Key": configured or ""}):
        r = client.request(method, url, headers=headers, json={"status": "done"})
        assert r.status_code == 503, (configured, headers, r.status_code)


def test_list_filter_search_pagination(client, seeded, auth):
    r = client.get("/api/leads", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 10 and len(body["items"]) == 10
    assert body["items"][0]["id"] > body["items"][-1]["id"]

    r = client.get("/api/leads", params={"status": "done"}, headers=auth)
    assert r.json()["total"] == 2
    assert all(i["status"] == "done" for i in r.json()["items"])

    r = client.get("/api/leads", params={"search": "смирнова"}, headers=auth)
    assert [i["full_name"] for i in r.json()["items"]] == ["Анна Смирнова"]

    r = client.get("/api/leads", params={"limit": 3, "offset": 3}, headers=auth)
    body = r.json()
    assert body["total"] == 10 and len(body["items"]) == 3
    assert body["limit"] == 3 and body["offset"] == 3


@pytest.mark.parametrize(
    "params",
    [{"status": "unknown"}, {"limit": 0}, {"limit": 501}, {"offset": -1}],
)
def test_list_invalid_params_422(client, seeded, auth, params):
    assert client.get("/api/leads", params=params, headers=auth).status_code == 422


def test_stats(client, seeded, auth):
    r = client.get("/api/leads/stats", headers=auth)
    assert r.status_code == 200
    assert r.json() == {"total": 10, "new": 4, "in_progress": 2, "done": 2, "archived": 2}


def test_get_lead_and_404(client, seeded, auth):
    r = client.get("/api/leads/1", headers=auth)
    assert r.status_code == 200 and r.json()["full_name"] == "Анна Смирнова"
    assert client.get("/api/leads/9999", headers=auth).status_code == 404


def test_patch_status(client, seeded, auth):
    before = client.get("/api/leads/1", headers=auth).json()
    r = client.patch("/api/leads/1/status", json={"status": "in_progress"}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "in_progress"
    assert body["created_at"] == before["created_at"]
    assert body["updated_at"] >= before["updated_at"]
    assert client.get("/api/leads/1", headers=auth).json()["status"] == "in_progress"


def test_patch_status_invalid_and_404(client, seeded, auth):
    assert (
        client.patch("/api/leads/1/status", json={"status": "deleted"}, headers=auth).status_code
        == 422
    )
    assert client.patch("/api/leads/1/status", json={}, headers=auth).status_code == 422
    assert (
        client.patch("/api/leads/9999/status", json={"status": "done"}, headers=auth).status_code
        == 404
    )


FORMULA_PAYLOADS = [
    "=1+1",
    "+7 (cmd)",
    "-2+3",
    "@SUM(A1:A2)",
    "\tTAB",
    "\rCR",
]


@pytest.fixture
def injection_repo(api_env, repo: LeadRepository) -> LeadRepository:
    for payload in FORMULA_PAYLOADS:
        repo.create_lead(full_name="Тест", contact="payload", service="Другое", comment=payload)
    repo.create_lead(full_name="Обычное имя", contact="@normal", service="Другое", comment="ок")
    return repo


def test_export_csv(client, injection_repo, auth):
    r = client.get("/api/leads/export.csv", headers=auth)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")
    text = r.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert rows[0][0] == "ID" and "Комментарий" in rows[0]
    assert len(rows) == 1 + 7
    comment_idx = rows[0].index("Комментарий")
    comments = [row[comment_idx] for row in rows[1:]]
    for payload in FORMULA_PAYLOADS:
        assert "'" + payload in comments, payload
        assert payload not in comments
    assert "ок" in comments
    contact_idx = rows[0].index("Контакт")
    assert "'@normal" in [row[contact_idx] for row in rows[1:]]


def test_export_csv_filter(client, seeded, auth):
    r = client.get("/api/leads/export.csv", params={"status": "archived"}, headers=auth)
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    assert len(rows) == 3


def test_export_xlsx(client, injection_repo, auth):
    r = client.get("/api/leads/export.xlsx", headers=auth)
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.active
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref is not None and ws.auto_filter.ref.startswith("A1:")
    assert ws["A1"].value == "ID" and ws["A1"].font.bold
    assert ws.max_row == 8
    headers = [c.value for c in ws[1]]
    comment_col = headers.index("Комментарий") + 1
    values = []
    for row in range(2, ws.max_row + 1):
        cell = ws.cell(row=row, column=comment_col)
        assert cell.data_type != "f"
        values.append(cell.value)
    for payload in FORMULA_PAYLOADS:
        # openpyxl при чтении нормализует \r в \n; префикс-апостроф должен остаться.
        assert "'" + payload in values or "'" + payload.replace("\r", "\n") in values, payload
    assert ws.column_dimensions["E"].width > 8
