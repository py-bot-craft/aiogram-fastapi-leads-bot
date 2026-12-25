"""Админ-API заявок на FastAPI. Все /api/* защищены заголовком X-API-Key (fail-closed)."""

from __future__ import annotations

import hmac
import logging
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from src import __version__
from src.config import get_admin_api_key, get_database_path, load_dotenv_if_present
from src.export import leads_to_csv, leads_to_xlsx
from src.storage import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    Lead,
    LeadRepository,
    LeadStatus,
    StorageError,
)

logger = logging.getLogger(__name__)

EXPORT_MAX_ROWS = MAX_LIMIT * 100


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telegram_user_id: int | None
    telegram_username: str | None
    full_name: str
    contact: str
    service: str
    comment: str
    status: LeadStatus
    created_at: str
    updated_at: str


class LeadListOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[LeadOut]


class StatsOut(BaseModel):
    total: int
    new: int
    in_progress: int
    done: int
    archived: int


class StatusUpdate(BaseModel):
    status: LeadStatus = Field(description="new | in_progress | done | archived")


class HealthOut(BaseModel):
    status: str
    version: str


def _lead_out(lead: Lead) -> LeadOut:
    return LeadOut.model_validate(lead.to_dict())


def require_api_key(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    """Проверяет X-API-Key. Если ADMIN_API_KEY не задан — 503 (никогда не пропускаем)."""
    expected = get_admin_api_key()
    if not expected:
        logger.error("ADMIN_API_KEY не задан — админ-API закрыт (fail-closed)")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Админ-API не настроен: задайте ADMIN_API_KEY",
        )
    provided = (x_api_key or "").strip()
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный или отсутствующий X-API-Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )


Protected = Depends(require_api_key)


def get_repo() -> LeadRepository:
    repo = LeadRepository(get_database_path())
    repo.init_schema()
    return repo


Repo = Annotated[LeadRepository, Depends(get_repo)]


def create_app() -> FastAPI:
    load_dotenv_if_present()
    app = FastAPI(
        title="Leads Admin API",
        version=__version__,
        description="Просмотр, фильтрация, смена статусов и экспорт заявок из Telegram-бота.",
    )

    @app.get("/health", response_model=HealthOut, tags=["system"])
    def health() -> HealthOut:
        """Публичная проверка живости. Секреты и настройки не раскрываются."""
        return HealthOut(status="ok", version=__version__)

    @app.get(
        "/api/leads",
        response_model=LeadListOut,
        dependencies=[Protected],
        tags=["leads"],
    )
    def list_leads(
        repo: Repo,
        status_filter: Annotated[LeadStatus | None, Query(alias="status")] = None,
        search: Annotated[str | None, Query(max_length=200)] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> LeadListOut:
        try:
            items = repo.list_leads(status=status_filter, search=search, limit=limit, offset=offset)
            total = repo.count_leads(status=status_filter, search=search)
        except StorageError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return LeadListOut(
            total=total, limit=limit, offset=offset, items=[_lead_out(i) for i in items]
        )

    @app.get(
        "/api/leads/stats",
        response_model=StatsOut,
        dependencies=[Protected],
        tags=["leads"],
    )
    def leads_stats(repo: Repo) -> StatsOut:
        return StatsOut(**repo.get_stats())

    @app.get("/api/leads/export.csv", dependencies=[Protected], tags=["export"])
    def export_csv(
        repo: Repo,
        status_filter: Annotated[LeadStatus | None, Query(alias="status")] = None,
        search: Annotated[str | None, Query(max_length=200)] = None,
    ) -> Response:
        leads = _all_leads(repo, status_filter, search)
        return Response(
            content=leads_to_csv(leads),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="leads.csv"'},
        )

    @app.get("/api/leads/export.xlsx", dependencies=[Protected], tags=["export"])
    def export_xlsx(
        repo: Repo,
        status_filter: Annotated[LeadStatus | None, Query(alias="status")] = None,
        search: Annotated[str | None, Query(max_length=200)] = None,
    ) -> Response:
        leads = _all_leads(repo, status_filter, search)
        return Response(
            content=leads_to_xlsx(leads),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="leads.xlsx"'},
        )

    @app.get(
        "/api/leads/{lead_id}",
        response_model=LeadOut,
        dependencies=[Protected],
        tags=["leads"],
    )
    def get_lead(lead_id: int, repo: Repo) -> LeadOut:
        lead = repo.get_lead(lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        return _lead_out(lead)

    @app.patch(
        "/api/leads/{lead_id}/status",
        response_model=LeadOut,
        dependencies=[Protected],
        tags=["leads"],
    )
    def update_status(lead_id: int, payload: StatusUpdate, repo: Repo) -> LeadOut:
        lead = repo.update_lead_status(lead_id, payload.status)
        if lead is None:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        return _lead_out(lead)

    @app.exception_handler(StorageError)
    async def _storage_error_handler(_request: Any, exc: StorageError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    return app


def _all_leads(
    repo: LeadRepository, status_filter: LeadStatus | None, search: str | None
) -> list[Lead]:
    leads: list[Lead] = []
    offset = 0
    while True:
        chunk = repo.list_leads(status=status_filter, search=search, limit=MAX_LIMIT, offset=offset)
        leads.extend(chunk)
        if len(chunk) < MAX_LIMIT or len(leads) >= EXPORT_MAX_ROWS:
            return leads
        offset += MAX_LIMIT


app = create_app()
