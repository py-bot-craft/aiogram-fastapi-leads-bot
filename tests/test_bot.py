"""Офлайн-тесты FSM-бота: апдейты прогоняются через Dispatcher с поддельным Bot (без сети)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from src import bot as bot_module
from src.bot import BTN_NEW, LeadForm, create_dispatcher, format_summary
from src.config import ConfigError, get_bot_token
from src.storage import LeadRepository

FAKE_TOKEN = "123456:" + "A" * 35
USER = User(id=555, is_bot=False, first_name="Иван", username="ivan_test")
CHAT = Chat(id=555, type="private")


class FakeSession(BaseSession):
    """Записывает исходящие вызовы Telegram API вместо отправки."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []

    async def close(self) -> None:
        return None

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout=None) -> Any:
        self.calls.append(method)
        if type(method).__name__ == "SendMessage":
            return Message(
                message_id=len(self.calls) + 1000,
                date=datetime.now(UTC),
                chat=CHAT,
                text=method.text,
            ).as_(bot)
        return True

    async def stream_content(self, *args: Any, **kwargs: Any):  # pragma: no cover
        yield b""

    def texts(self) -> list[str]:
        return [getattr(c, "text", "") or "" for c in self.calls]

    def last_text(self) -> str:
        texts = [t for t in self.texts() if t]
        return texts[-1] if texts else ""


class Harness:
    def __init__(self, repo: LeadRepository) -> None:
        self.session = FakeSession()
        self.bot = Bot(token=FAKE_TOKEN, session=self.session)
        self.dp = create_dispatcher(repo)
        self.repo = repo
        self._uid = 0
        self.key = StorageKey(bot_id=self.bot.id, chat_id=CHAT.id, user_id=USER.id)

    async def send(self, text: str) -> None:
        self._uid += 1
        msg = Message(
            message_id=self._uid, date=datetime.now(UTC), chat=CHAT, from_user=USER, text=text
        )
        await self.dp.feed_update(self.bot, Update(update_id=self._uid, message=msg))

    async def click(self, data: str) -> None:
        self._uid += 1
        msg = Message(
            message_id=self._uid, date=datetime.now(UTC), chat=CHAT, from_user=USER, text="кнопка"
        )
        cb = CallbackQuery(
            id=str(self._uid), from_user=USER, chat_instance="ci", message=msg, data=data
        )
        await self.dp.feed_update(self.bot, Update(update_id=self._uid, callback_query=cb))

    async def state(self) -> str | None:
        return await self.dp.storage.get_state(self.key)

    async def data(self) -> dict[str, Any]:
        return await self.dp.storage.get_data(self.key)


@pytest.fixture
def h(repo: LeadRepository) -> Harness:
    return Harness(repo)


async def _fill_until_comment(h: Harness) -> None:
    await h.send("/new")
    await h.send("Иван Петров")
    await h.send("+7 900 123-45-67")
    await h.click("svc:bot")


async def test_start_shows_welcome(h: Harness):
    await h.send("/start")
    assert any("Оставить заявку" in t for t in h.session.texts())
    assert await h.state() is None


async def test_full_flow_creates_lead(h: Harness):
    await h.send("/start")
    await h.send("/new")
    assert await h.state() == LeadForm.waiting_name.state
    assert "Как вас зовут" in h.session.last_text()

    await h.send("  Иван   Петров ")
    assert await h.state() == LeadForm.waiting_contact.state
    assert (await h.data())["full_name"] == "Иван Петров"

    await h.send("+7 900 123-45-67")
    assert await h.state() == LeadForm.waiting_service.state
    markup = h.session.calls[-1].reply_markup
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "svc:bot" in callbacks and "lead:cancel" in callbacks

    await h.click("svc:bot")
    assert await h.state() == LeadForm.waiting_comment.state

    await h.send("Нужен бот для записи клиентов")
    assert await h.state() == LeadForm.confirmation.state
    summary = h.session.last_text()
    assert "Иван Петров" in summary and "Telegram-бот" in summary

    await h.click("lead:confirm")
    assert await h.state() is None
    assert "Заявка №1 принята" in h.session.last_text()

    leads = h.repo.list_leads()
    assert len(leads) == 1
    lead = leads[0]
    assert lead.full_name == "Иван Петров"
    assert lead.contact == "+7 900 123-45-67"
    assert lead.service == "Telegram-бот"
    assert lead.comment == "Нужен бот для записи клиентов"
    assert lead.telegram_user_id == 555
    assert lead.telegram_username == "ivan_test"
    assert lead.status == "new"


async def test_button_new_and_skip_comment(h: Harness):
    await h.send(BTN_NEW)
    assert await h.state() == LeadForm.waiting_name.state
    await h.send("Мария")
    await h.send("maria@example.com")
    await h.click("svc:excel")
    await h.click("lead:skip_comment")
    assert await h.state() == LeadForm.confirmation.state
    await h.click("lead:confirm")
    lead = h.repo.list_leads()[0]
    assert lead.comment == ""
    assert lead.service == "Обработка Excel / CSV"


async def test_inline_new_button(h: Harness):
    await h.click("lead:new")
    assert await h.state() == LeadForm.waiting_name.state


@pytest.mark.parametrize("bad_name", ["И", "12345", "x" * 81, "<script>"])
async def test_invalid_name_keeps_state(h: Harness, bad_name):
    await h.send("/new")
    await h.send(bad_name)
    assert await h.state() == LeadForm.waiting_name.state
    assert "Попробуйте ещё раз" in h.session.last_text()


@pytest.mark.parametrize("bad_contact", ["abc", "12", "не контакт вовсе", "@ab"])
async def test_invalid_contact_keeps_state(h: Harness, bad_contact):
    await h.send("/new")
    await h.send("Иван")
    await h.send(bad_contact)
    assert await h.state() == LeadForm.waiting_contact.state
    assert "Попробуйте ещё раз" in h.session.last_text()


async def test_service_must_be_chosen_by_button(h: Harness):
    await h.send("/new")
    await h.send("Иван")
    await h.send("@ivan_test")
    await h.send("бот пожалуйста")
    assert await h.state() == LeadForm.waiting_service.state
    assert "кнопкой" in h.session.last_text()
    await h.click("svc:unknown")
    assert await h.state() == LeadForm.waiting_service.state


async def test_too_long_comment_rejected(h: Harness):
    await _fill_until_comment(h)
    await h.send("я" * 1001)
    assert await h.state() == LeadForm.waiting_comment.state
    assert "слишком длинный" in h.session.last_text()


@pytest.mark.parametrize("stage", [0, 1, 2, 3])
async def test_cancel_command_clears_state(h: Harness, stage):
    steps = ["/new", "Иван Петров", "+7 900 123-45-67"]
    for step in steps[: stage + 1]:
        await h.send(step)
    if stage == 3:
        await h.click("svc:bot")
    assert await h.state() is not None
    await h.send("/cancel")
    assert await h.state() is None
    assert await h.data() == {}
    assert "отменена" in h.session.last_text()
    assert h.repo.count_leads() == 0


async def test_cancel_inline_button(h: Harness):
    await _fill_until_comment(h)
    await h.send("комментарий")
    await h.click("lead:cancel")
    assert await h.state() is None
    assert h.repo.count_leads() == 0


async def test_cancel_without_form(h: Harness):
    await h.send("/cancel")
    assert "нет активной заявки" in h.session.last_text()


async def test_confirm_outside_state_does_nothing(h: Harness):
    await h.click("lead:confirm")
    assert h.repo.count_leads() == 0


async def test_fallback_hint(h: Harness):
    await h.send("привет")
    assert "/new" in h.session.last_text()


def test_format_summary_handles_empty_comment():
    text = format_summary({"full_name": "Иван", "contact": "@ivan1", "service": "api"})
    assert "Комментарий: —" in text
    assert "API / интеграция" in text


def test_bot_token_fail_closed(monkeypatch):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    with pytest.raises(ConfigError):
        get_bot_token()
    monkeypatch.setenv("BOT_TOKEN", "   ")
    with pytest.raises(ConfigError):
        get_bot_token()
    monkeypatch.setenv("BOT_TOKEN", "your_telegram_bot_token_here")
    with pytest.raises(ConfigError):
        get_bot_token()
    monkeypatch.setenv("BOT_TOKEN", FAKE_TOKEN)
    assert get_bot_token() == FAKE_TOKEN


async def test_run_bot_without_token_fails_before_network(monkeypatch, tmp_path):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setattr(bot_module, "load_dotenv_if_present", lambda *a, **k: None)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "x.db"))
    with pytest.raises(ConfigError):
        await bot_module.run_bot()


def test_dispatcher_has_repo(repo: LeadRepository):
    dp = create_dispatcher(repo)
    assert dp["repo"] is repo
