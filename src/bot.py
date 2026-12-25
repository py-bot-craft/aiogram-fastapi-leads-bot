"""Telegram-бот приёма заявок на aiogram 3 (FSM: имя → контакт → услуга → комментарий → подтверждение)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from src.config import ConfigError, get_bot_token, get_database_path, load_dotenv_if_present
from src.storage import LeadRepository
from src.validation import (
    SERVICES,
    validate_comment,
    validate_contact,
    validate_name,
    validate_service,
)

logger = logging.getLogger(__name__)


BTN_NEW = "📝 Оставить заявку"
BTN_CANCEL = "❌ Отмена"

CB_NEW = "lead:new"
CB_CANCEL = "lead:cancel"
CB_CONFIRM = "lead:confirm"
CB_SERVICE_PREFIX = "svc:"
CB_SKIP_COMMENT = "lead:skip_comment"

WELCOME_TEXT = (
    "Здравствуйте! Я помогу оставить заявку.\n"
    "Нажмите «Оставить заявку» или отправьте /new. Отменить заполнение — /cancel."
)


class LeadForm(StatesGroup):
    waiting_name = State()
    waiting_contact = State()
    waiting_service = State()
    waiting_comment = State()
    confirmation = State()


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_NEW)]], resize_keyboard=True)


def start_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=BTN_NEW, callback_data=CB_NEW)]]
    )


def services_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=title, callback_data=f"{CB_SERVICE_PREFIX}{code}")]
        for code, title in SERVICES.items()
    ]
    rows.append([InlineKeyboardButton(text=BTN_CANCEL, callback_data=CB_CANCEL)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def comment_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Пропустить", callback_data=CB_SKIP_COMMENT)],
            [InlineKeyboardButton(text=BTN_CANCEL, callback_data=CB_CANCEL)],
        ]
    )


def confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Отправить", callback_data=CB_CONFIRM),
                InlineKeyboardButton(text=BTN_CANCEL, callback_data=CB_CANCEL),
            ]
        ]
    )


def format_summary(data: dict[str, Any]) -> str:
    comment = data.get("comment") or "—"
    return (
        "Проверьте заявку:\n"
        f"👤 Имя: {data.get('full_name', '')}\n"
        f"📞 Контакт: {data.get('contact', '')}\n"
        f"🛠 Услуга: {SERVICES.get(str(data.get('service', '')), '')}\n"
        f"💬 Комментарий: {comment}"
    )


async def _begin_form(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(LeadForm.waiting_name)
    await message.answer("Как вас зовут? Напишите имя (отменить — /cancel).")


async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(WELCOME_TEXT, reply_markup=main_menu_kb())
    await message.answer("Готовы оставить заявку?", reply_markup=start_inline_kb())


async def cmd_new(message: Message, state: FSMContext) -> None:
    await _begin_form(message, state)


async def cb_new(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _begin_form(callback.message, state)


async def cmd_cancel(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    await state.clear()
    if current is None:
        await message.answer("Сейчас нет активной заявки.", reply_markup=main_menu_kb())
    else:
        await message.answer("Заявка отменена.", reply_markup=main_menu_kb())


async def cb_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Отменено")
    if isinstance(callback.message, Message):
        await callback.message.answer("Заявка отменена.", reply_markup=main_menu_kb())


async def process_name(message: Message, state: FSMContext) -> None:
    result = validate_name(message.text)
    if not result.ok:
        await message.answer(f"{result.error} Попробуйте ещё раз.")
        return
    await state.update_data(full_name=result.value)
    await state.set_state(LeadForm.waiting_contact)
    await message.answer("Как с вами связаться? Телефон, @username в Telegram или email.")


async def process_contact(message: Message, state: FSMContext) -> None:
    result = validate_contact(message.text)
    if not result.ok:
        await message.answer(f"{result.error} Попробуйте ещё раз.")
        return
    await state.update_data(contact=result.value)
    await state.set_state(LeadForm.waiting_service)
    await message.answer("Какая услуга вас интересует?", reply_markup=services_kb())


async def process_service(callback: CallbackQuery, state: FSMContext) -> None:
    code = (callback.data or "")[len(CB_SERVICE_PREFIX) :]
    result = validate_service(code)
    if not result.ok:
        await callback.answer(result.error, show_alert=True)
        return
    await state.update_data(service=result.value)
    await state.set_state(LeadForm.waiting_comment)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Опишите задачу в паре предложений или нажмите «Пропустить».",
            reply_markup=comment_kb(),
        )


async def service_needs_button(message: Message) -> None:
    await message.answer("Пожалуйста, выберите услугу кнопкой.", reply_markup=services_kb())


async def _ask_confirmation(message: Message, state: FSMContext, comment: str) -> None:
    await state.update_data(comment=comment)
    await state.set_state(LeadForm.confirmation)
    data = await state.get_data()
    await message.answer(format_summary(data), reply_markup=confirm_kb())


async def process_comment(message: Message, state: FSMContext) -> None:
    result = validate_comment(message.text)
    if not result.ok:
        await message.answer(f"{result.error} Сократите текст и отправьте снова.")
        return
    await _ask_confirmation(message, state, result.value)


async def skip_comment(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _ask_confirmation(callback.message, state, "")


async def confirm_lead(callback: CallbackQuery, state: FSMContext, repo: LeadRepository) -> None:
    data = await state.get_data()
    required = ("full_name", "contact", "service")
    if any(not data.get(key) for key in required):
        await state.clear()
        await callback.answer("Данные заявки потеряны, начните заново: /new", show_alert=True)
        return
    user = callback.from_user
    lead = await asyncio.to_thread(
        repo.create_lead,
        full_name=str(data["full_name"]),
        contact=str(data["contact"]),
        service=SERVICES.get(str(data["service"]), str(data["service"])),
        comment=str(data.get("comment") or ""),
        telegram_user_id=user.id if user else None,
        telegram_username=user.username if user else None,
    )
    await state.clear()
    logger.info("Создана заявка #%s", lead.id)
    await callback.answer("Заявка принята")
    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"Спасибо! Заявка №{lead.id} принята. Мы свяжемся с вами в ближайшее время.\n"
            "Новая заявка — /new.",
            reply_markup=main_menu_kb(),
        )


async def confirmation_needs_button(message: Message) -> None:
    await message.answer("Нажмите «✅ Отправить» или «❌ Отмена».", reply_markup=confirm_kb())


async def fallback(message: Message) -> None:
    await message.answer(
        "Чтобы оставить заявку, нажмите «Оставить заявку» или отправьте /new.",
        reply_markup=main_menu_kb(),
    )


def create_dispatcher(repo: LeadRepository) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp["repo"] = repo
    router = Router(name="leads")
    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_new, Command("new"))
    router.message.register(cmd_new, F.text == BTN_NEW)
    router.callback_query.register(cb_new, F.data == CB_NEW)
    router.message.register(cmd_cancel, Command("cancel"))
    router.message.register(cmd_cancel, F.text == BTN_CANCEL)
    router.callback_query.register(cb_cancel, F.data == CB_CANCEL)
    router.message.register(process_name, StateFilter(LeadForm.waiting_name))
    router.message.register(process_contact, StateFilter(LeadForm.waiting_contact))
    router.callback_query.register(
        process_service, StateFilter(LeadForm.waiting_service), F.data.startswith(CB_SERVICE_PREFIX)
    )
    router.message.register(service_needs_button, StateFilter(LeadForm.waiting_service))
    router.message.register(process_comment, StateFilter(LeadForm.waiting_comment))
    router.callback_query.register(
        skip_comment, StateFilter(LeadForm.waiting_comment), F.data == CB_SKIP_COMMENT
    )
    router.callback_query.register(
        confirm_lead, StateFilter(LeadForm.confirmation), F.data == CB_CONFIRM
    )
    router.message.register(confirmation_needs_button, StateFilter(LeadForm.confirmation))
    router.message.register(fallback, StateFilter(None))
    dp.include_router(router)
    return dp


async def run_bot() -> None:
    load_dotenv_if_present()
    token = get_bot_token()  # fail-closed: без токена не стартуем
    repo = LeadRepository(get_database_path())
    repo.init_schema()
    bot = Bot(token=token)
    dp = create_dispatcher(repo)
    logger.info("Бот запущен")
    await dp.start_polling(bot)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        asyncio.run(run_bot())
    except ConfigError as exc:
        logger.error("%s", exc)
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        logger.info("Бот остановлен")


if __name__ == "__main__":
    main()
