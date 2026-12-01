"""Разделы бота: главное меню, настройки, «Учёт и финансы» (расходы, показания,
оплата, отчёты, карта базы), задачи.

UI-обёртки над сервисами (settings/expense/reading/adjustment/payment/report/task).
Бизнес-логика и расчёты — в сервисах и покрыты тестами.

Навигация построена на инлайн-кнопках (callback_data), поэтому переход в любой
раздел работает всегда — в том числе посреди незавершённого ввода: callback не
перехватывается обработчиками FSM-состояний и сбрасывает состояние. Ожидание
текстового сообщения (FSM) остаётся только там, где нужно ввести непредсказуемое
значение — сумму, показания, текст/дату задачи, причину корректировки.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html import escape
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    InputMediaDocument,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from sqlalchemy import select

from app.config import get_settings
from app.services import karta_link
from app.utils.logger import logger
from app.bot.keyboards import cancel_kb, finance_back_kb, finance_menu_kb, main_menu_kb
from app.db.base import async_session_factory
from app.db.enums import ChargeType, DataSource, ExpenseCategory, LeaseStatus, UserRole
from app.db.models import Charge, Lease, Meter, MeterReading, Premises, StandaloneReceipt, Tenant, User
from app.services import (
    adjustment_service,
    billing_service,
    expense_service,
    karta_service,
    landlord_service,
    payment_service,
    reading_service,
    report_service,
    reset_service,
    settings_service,
    task_service,
)

router = Router()


# Лимит длины сообщения Telegram — 4096 символов; берём с запасом.
_TG_MAX_LEN = 4000


def _clip(text: str) -> str:
    """Обрезает текст до лимита Telegram, чтобы длинное сообщение не роняло бот."""
    if len(text) <= _TG_MAX_LEN:
        return text
    return text[: _TG_MAX_LEN - 1] + "…"


# Реестр «активного сообщения-панели» по чату. Позволяет мастерам жить в одном
# сообщении: навигация и шаги ввода правят одну и ту же панель, а сообщения
# пользователя удаляет FSMCleanupMiddleware. Хранится в памяти процесса.
_PANELS: dict[int, int] = {}


def _set_panel(message: Message) -> None:
    try:
        _PANELS[message.chat.id] = message.message_id
    except Exception:
        pass


async def edit_or_send(message: Message, text: str, reply_markup=None) -> None:
    """Навигация без спама: правит текущее сообщение бота, иначе шлёт новое.

    Используется в callback-хендлерах, чтобы переход в другое меню заменял
    предыдущее сообщение, а не добавлял новое. Текст обрезается до лимита Telegram.
    Отредактированное сообщение запоминается как «панель» чата.
    """
    text = _clip(text)
    try:
        await message.edit_text(text, reply_markup=reply_markup)
        _set_panel(message)
        return
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc):
            _set_panel(message)
            return
    except Exception:
        pass
    # Править нельзя (например, панель — файл карты): новое сообщение вместо старого.
    m = await message.answer(text, reply_markup=reply_markup)
    _set_panel(m)
    await _delete_safe(message)


async def _delete_safe(message) -> None:
    """Удаляет сообщение бота, не падая (уже удалено / старше 48 ч)."""
    try:
        await message.delete()
    except Exception:
        pass


async def send_panel(message: Message, text: str, reply_markup=None) -> Message:
    """Отправляет новое сообщение и делает его «панелью» чата (точки входа: /start, /menu)."""
    m = await message.answer(_clip(text), reply_markup=reply_markup)
    _set_panel(m)
    return m


async def wiz_reply(message: Message, text: str, reply_markup=None) -> None:
    """Ответ на ввод в мастере: правит панель чата, чтобы не плодить сообщения.

    Само сообщение пользователя удаляет FSMCleanupMiddleware — так в чате остаётся
    одно «живое» сообщение бота.
    """
    text = _clip(text)
    chat_id = message.chat.id
    pid = _PANELS.get(chat_id)
    if pid:
        try:
            await message.bot.edit_message_text(text, chat_id=chat_id, message_id=pid, reply_markup=reply_markup)
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc):
                return
        except Exception:
            pass
    m = await message.answer(text, reply_markup=reply_markup)
    _set_panel(m)
    if pid:  # старую панель (её нельзя было править) убираем — в чате одно сообщение
        try:
            await message.bot.delete_message(chat_id, pid)
        except Exception:
            pass


# Настройки, доступные для правки через бота: ключ -> подпись
_EDITABLE_SETTINGS = {
    "electricity_tariff": "Тариф ₽/кВт·ч",
    "electricity_coeff": "Коэффициент электричества",
    "penalty_rate": "Ставка пени, %/день",
    "server_cost": "Серверная, ₽/мес",
    "salary_cost": "Зарплаты, ₽/мес",
}

_EXPENSE_CHOICES = {
    "travel": "Командировочные",
    "repair": "Текущий ремонт",
    "docs": "Документация",
    "taxes": "Налоги",
    "other": "Прочее",
}


class SettingFSM(StatesGroup):
    value = State()


class ExpenseFSM(StatesGroup):
    amount = State()


class AdjustFSM(StatesGroup):
    amount = State()
    reason = State()


class ReadingFSM(StatesGroup):
    value = State()


class TaskFSM(StatesGroup):
    add_title = State()
    add_assignee = State()
    add_assignee_text = State()
    add_priority = State()
    add_date = State()
    bulk_titles = State()
    edit_title = State()
    edit_priority = State()
    edit_date = State()
    edit_assignee_text = State()


# Предустановленные адресаты задач
_ASSIGNEES = {"mitya": "Митя", "alexey": "Алексей"}


def _assignee_label(assignee: str | None) -> str:
    return f"👤 {assignee}" if assignee else "👥 общая"


def _assignee_kb(add_cb_prefix: str) -> InlineKeyboardMarkup:
    """Клавиатура выбора адресата. Кнопки формируют callback f'{prefix}:{code}'."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Митя", callback_data=f"{add_cb_prefix}:mitya"),
         InlineKeyboardButton(text="👤 Алексей", callback_data=f"{add_cb_prefix}:alexey")],
        [InlineKeyboardButton(text="✍️ Ввести имя", callback_data=f"{add_cb_prefix}:text"),
         InlineKeyboardButton(text="👥 Общая", callback_data=f"{add_cb_prefix}:none")],
        [InlineKeyboardButton(text="✖️ Отмена", callback_data="menu:tasks")],
    ])


class PayFSM(StatesGroup):
    amount = State()


class IncomeFSM(StatesGroup):
    cash = State()
    electricity = State()


async def _landlord_id(session, tg_id: int) -> int | None:
    """landlord_id оператора: по пользователю, иначе единственный арендодатель."""
    result = await session.execute(select(User.landlord_id).where(User.tg_id == tg_id))
    lid = result.scalar_one_or_none()
    if lid is not None:
        return lid
    return await landlord_service.get_default_landlord_id(session)


async def _is_admin(session, tg_id: int) -> bool:
    if tg_id in get_settings().admin_ids:
        return True
    user = (await session.execute(select(User).where(User.tg_id == tg_id, User.is_active.is_(True)))).scalar_one_or_none()
    return user is not None and user.role in (UserRole.owner, UserRole.admin)


def _notif_banner(count: int) -> str:
    """Жирная плашка со счётчиком уведомлений по задачам (пусто, если их нет).

    Показывается вверху всех меню, КРОМЕ раздела «Задачи» (там своя строка).
    """
    return f"<b>🔔 Уведомления по задачам: {count}</b>\n\n" if count else ""


async def _tasks_notif_count(tg_id: int) -> int:
    """Число непрочитанных уведомлений по задачам оператора (для плашки/счётчика)."""
    async with async_session_factory() as session:
        lid = await _landlord_id(session, tg_id)
        return await task_service.count_task_notifications(session, lid) if lid else 0


def _parse_amount(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ".").replace(" ", ""))
    except (InvalidOperation, ValueError):
        return None


def _parse_date(text: str) -> date | None:
    """Парсит дату ДД.ММ.ГГГГ."""
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


# --- Главное меню ----------------------------------------------------------
async def show_main_menu(message: Message, *, edit: bool = False) -> None:
    """Показывает главное меню (инлайн). edit — правит текущее сообщение."""
    # В приватном чате id чата = tg_id пользователя.
    text = _notif_banner(await _tasks_notif_count(message.chat.id)) + "Главное меню — выберите раздел:"
    if edit:
        await edit_or_send(message, text, reply_markup=main_menu_kb())
    else:
        await send_panel(message, text, reply_markup=main_menu_kb())


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await show_main_menu(message)


@router.callback_query(F.data == "nav:home")
async def nav_home(callback: CallbackQuery, state: FSMContext) -> None:
    """Возврат в главное меню из любого места, сброс незавершённого ввода."""
    await state.clear()
    await show_main_menu(callback.message, edit=True)
    await callback.answer()


# --- Учёт и финансы --------------------------------------------------------
@router.callback_query(F.data == "menu:finance")
async def finance_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    banner = _notif_banner(await _tasks_notif_count(callback.from_user.id))
    await edit_or_send(callback.message, banner + "<b>💼 Учёт и финансы</b> — что открыть?", reply_markup=finance_menu_kb())
    await callback.answer()


# --- Настройки -------------------------------------------------------------
@router.callback_query(F.data == "menu:settings")
async def settings_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        enabled = bool(lid and await settings_service.get_setting(session, lid, "penalty_enabled") == "1")
        can_reset = await _is_admin(session, callback.from_user.id)
    rows = [[InlineKeyboardButton(text=f"Пеня: {'включена ✅' if enabled else 'выключена ⏸'}", callback_data="penalty:toggle")]]
    rows += [
        [InlineKeyboardButton(text=title, callback_data=f"set:{key}")]
        for key, title in _EDITABLE_SETTINGS.items()
    ]
    if can_reset:
        rows.append([InlineKeyboardButton(text="🧹 Сброс тестовых данных", callback_data="reset:menu")])
    rows.append([InlineKeyboardButton(text="◀️ В меню", callback_data="nav:home")])
    banner = _notif_banner(await _tasks_notif_count(callback.from_user.id))
    await edit_or_send(callback.message, banner + "Выберите параметр для изменения:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("set:"))
async def settings_pick(callback: CallbackQuery, state: FSMContext) -> None:
    key = callback.data.split(":", 1)[1]
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        current = await settings_service.get_setting(session, lid, key) if lid else None
    await state.update_data(setting_key=key)
    await state.set_state(SettingFSM.value)
    await edit_or_send(callback.message, 
        f"{_EDITABLE_SETTINGS.get(key, key)} (текущее: {current}).\nВведите новое значение:",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.message(SettingFSM.value)
async def settings_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    key = data["setting_key"]
    if _parse_amount(message.text) is None:
        await wiz_reply(message, "❌ Введите число. Повторите:", reply_markup=cancel_kb())
        return
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        await settings_service.set_setting(session, lid, key, message.text.replace(",", ".").strip())
        await session.commit()
    await state.clear()
    await wiz_reply(message, "✅ Значение сохранено.", reply_markup=main_menu_kb())


@router.callback_query(F.data == "penalty:toggle")
async def penalty_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        if not lid:
            await callback.answer("Арендодатель не найден", show_alert=True)
            return
        enabled = await settings_service.get_setting(session, lid, "penalty_enabled") == "1"
        await settings_service.set_setting(session, lid, "penalty_enabled", "0" if enabled else "1")
        await session.commit()
    await edit_or_send(callback.message,
        "Пеня выключена. Уже начисленная пеня сохранена." if enabled else
        "Пеня включена. При следующем ежедневном расчёте она будет начислена за весь срок просрочки, в том числе за прошлые месяцы.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ Настройки", callback_data="menu:settings")]]))
    await callback.answer()


def _shift_month(period: date, months: int) -> date:
    index = period.year * 12 + period.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


@router.callback_query(F.data == "reset:menu")
async def reset_menu(callback: CallbackQuery, state: FSMContext) -> None:
    async with async_session_factory() as session:
        if not await _is_admin(session, callback.from_user.id):
            await callback.answer("Доступно только администратору", show_alert=True)
            return
    await state.clear()
    code = _period_code(date.today())
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 За месяц", callback_data=f"reset:month:{code}")],
        [InlineKeyboardButton(text="🗑 За всё время", callback_data="reset:prepare:all")],
        [InlineKeyboardButton(text="◀️ Настройки", callback_data="menu:settings")],
    ])
    await edit_or_send(callback.message, "Сброс тестовых данных: удаляются отметки оплат, свободные поступления и начисленная пеня. Начисления аренды и электричества сохраняются. При сбросе месяца нераспределённые суммы без указанного периода сохраняются; сброс за всё время удаляет их.", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("reset:month:"))
async def reset_month(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        period = _period_from_code(callback.data.split(":")[2])
        prev, next_ = _shift_month(period, -1), _shift_month(period, 1)
    except (ValueError, IndexError):
        await callback.answer("Некорректный месяц", show_alert=True)
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️", callback_data=f"reset:month:{_period_code(prev)}"),
         InlineKeyboardButton(text=_period_ru(period), callback_data=f"reset:prepare:{_period_code(period)}"),
         InlineKeyboardButton(text="▶️", callback_data=f"reset:month:{_period_code(next_)}")],
        [InlineKeyboardButton(text="Выбрать этот месяц", callback_data=f"reset:prepare:{_period_code(period)}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="reset:menu")],
    ])
    await edit_or_send(callback.message, f"Выберите месяц для сброса: {_period_ru(period)}", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("reset:prepare:"))
async def reset_prepare(callback: CallbackQuery, state: FSMContext) -> None:
    scope = callback.data.split(":")[2]
    try:
        label = "за всё время" if scope == "all" else f"за {_period_ru(_period_from_code(scope))}"
    except ValueError:
        await callback.answer("Некорректный месяц", show_alert=True)
        return
    await state.update_data(reset_scope=scope)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, сбросить", callback_data=f"reset:confirm:{scope}")],
        [InlineKeyboardButton(text="Отмена", callback_data="reset:menu")],
    ])
    await edit_or_send(callback.message, f"Удалить отметки оплат, свободные поступления и начисленную пеню {label}? Это действие нельзя отменить. Основные начисления сохранятся и снова станут неоплаченными.", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("reset:confirm:"))
async def reset_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    scope = callback.data.split(":")[2]
    if (await state.get_data()).get("reset_scope") != scope:
        await callback.answer("Подтвердите сброс заново", show_alert=True)
        return
    await state.update_data(reset_scope=None)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        if not await _is_admin(session, callback.from_user.id):
            await callback.answer("Доступно только администратору", show_alert=True)
            return
        if not lid:
            await callback.answer("Арендодатель не найден", show_alert=True)
            return
        period = None if scope == "all" else _period_from_code(scope)
        await reset_service.reset_finances(session, lid, period, date.today())
        await session.commit()
    await state.clear()
    await edit_or_send(callback.message, "✅ Отметки оплат и начисленная пеня сброшены. Если пеня включена, она может быть начислена снова при ежедневном расчёте.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ Настройки", callback_data="menu:settings")]]))
    await callback.answer()


# --- Расходы ---------------------------------------------------------------
# Русские названия всех категорий расходов (для списка и правки)
_EXPENSE_LABELS = {
    ExpenseCategory.server: "Серверная",
    ExpenseCategory.electricity: "Электричество",
    ExpenseCategory.salary: "Зарплаты",
    ExpenseCategory.travel: "Командировочные",
    ExpenseCategory.repair: "Текущий ремонт",
    ExpenseCategory.docs: "Документация",
    ExpenseCategory.taxes: "Налоги",
    ExpenseCategory.other: "Прочее",
}


def _expense_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить расход", callback_data="exp_add")],
        [InlineKeyboardButton(text="📋 Расходы месяца (правка)", callback_data="exp_list")],
        [InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance")],
    ])


@router.callback_query(F.data == "menu:expense")
async def expense_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    banner = _notif_banner(await _tasks_notif_count(callback.from_user.id))
    await edit_or_send(callback.message, banner + "<b>💸 Расходы</b> — что сделать?", reply_markup=_expense_menu_kb())
    await callback.answer()


@router.callback_query(F.data == "exp_add")
async def expense_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    rows = [
        [InlineKeyboardButton(text=title, callback_data=f"exp:{code}")]
        for code, title in _EXPENSE_CHOICES.items()
    ]
    rows.append([InlineKeyboardButton(text="◀️ К расходам", callback_data="menu:expense")])
    await edit_or_send(callback.message, "Категория расхода:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("exp:"))
async def expense_pick(callback: CallbackQuery, state: FSMContext) -> None:
    code = callback.data.split(":", 1)[1]
    await state.update_data(expense_category=code)
    await state.set_state(ExpenseFSM.amount)
    await edit_or_send(callback.message, f"Расход «{_EXPENSE_CHOICES[code]}». Введите сумму, ₽:", reply_markup=cancel_kb())
    await callback.answer()


@router.message(ExpenseFSM.amount)
async def expense_save(message: Message, state: FSMContext) -> None:
    amount = _parse_amount(message.text)
    if amount is None or amount <= 0:
        await wiz_reply(message, "❌ Введите положительную сумму. Повторите:", reply_markup=cancel_kb())
        return
    data = await state.get_data()
    category = ExpenseCategory(data["expense_category"])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        await expense_service.add_expense(
            session, landlord_id=lid, category=category, amount=amount, period=date.today()
        )
        await session.commit()
    await state.clear()
    await wiz_reply(message, f"✅ Расход {amount} ₽ добавлен.", reply_markup=_expense_menu_kb())


# Список расходов месяца + правка суммы (с аудитом) — вместо общей «Корректировки»
def _shift_month(period: date, delta: int) -> date:
    """Сдвигает период на delta месяцев (для навигации по месяцам)."""
    m = period.month - 1 + delta
    return date(period.year + m // 12, m % 12 + 1, 1)


@router.callback_query(F.data.startswith("exp_list"))
async def expense_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    parts = callback.data.split(":")
    period = _period_from_code(parts[1]) if len(parts) > 1 else billing_service.period_start(date.today())
    offset = int(parts[2]) if len(parts) > 2 else 0
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        items = await expense_service.list_expenses(session, lid, period) if lid else []
    page_size = 10
    offset = max(0, min(offset // page_size * page_size, (len(items) - 1) // page_size * page_size if items else 0))
    page = items[offset:offset + page_size]
    lines = [f"<b>💸 Расходы — {_period_ru(period)}</b> (нажмите № для правки суммы):"]
    if not items:
        lines.append("— пусто")
    else:
        lines.append(f"Стр. {offset // page_size + 1}/{(len(items) + page_size - 1) // page_size}")
    for i, e in enumerate(page, start=offset + 1):
        lines.append(f"{i}. {_EXPENSE_LABELS.get(e.category, e.category.value)}: {e.amount} ₽")
    num_buttons = [InlineKeyboardButton(text=str(i), callback_data=f"ecorr:{e.id}") for i, e in enumerate(page, start=offset + 1)]
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    nav = []
    if offset:
        nav.append(InlineKeyboardButton(text="◀️ Пред. стр.", callback_data=f"exp_list:{_period_code(period)}:{offset - page_size}"))
    if offset + page_size < len(items):
        nav.append(InlineKeyboardButton(text="След. стр. ▶️", callback_data=f"exp_list:{_period_code(period)}:{offset + page_size}"))
    if nav:
        rows.append(nav)
    rows.append([
        InlineKeyboardButton(text="◀️ Пред. месяц", callback_data=f"exp_list:{_period_code(_shift_month(period, -1))}"),
        InlineKeyboardButton(text="След. месяц ▶️", callback_data=f"exp_list:{_period_code(_shift_month(period, 1))}"),
    ])
    rows.append([InlineKeyboardButton(text="◀️ К расходам", callback_data="menu:expense")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("ecorr:"))
async def expense_correct_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.update_data(entity_type="expense", entity_id=int(callback.data.split(":", 1)[1]))
    await state.set_state(AdjustFSM.amount)
    await edit_or_send(callback.message, "Введите новую сумму расхода, ₽:", reply_markup=cancel_kb())
    await callback.answer()


# --- Правка доходов (начислений) по договору за месяц ----------------------
@router.callback_query(F.data.startswith("lchg:"))
async def lease_charges_list(callback: CallbackQuery, state: FSMContext) -> None:
    """Начисления договора за месяц (аренда/электричество/пеня) с правкой суммы."""
    await state.clear()
    parts = callback.data.split(":")
    lease_id = int(parts[1])
    period = _period_from_code(parts[2]) if len(parts) > 2 else billing_service.period_start(date.today())
    offset = int(parts[3]) if len(parts) > 3 else 0
    async with async_session_factory() as session:
        charges = (await session.execute(
            select(Charge).where(Charge.lease_id == lease_id, Charge.period == period).order_by(Charge.type, Charge.id)
        )).scalars().all()
    page_size = 10
    offset = max(0, min(offset // page_size * page_size, (len(charges) - 1) // page_size * page_size if charges else 0))
    page = charges[offset:offset + page_size]
    lines = [f"<b>💵 Начисления по договору — {_period_ru(period)}</b> (нажмите № для правки суммы):"]
    if not charges:
        lines.append("— начислений нет")
    else:
        lines.append(f"Стр. {offset // page_size + 1}/{(len(charges) + page_size - 1) // page_size}")
    for i, c in enumerate(page, start=offset + 1):
        lines.append(f"{i}. {_CHARGE_TYPE_LABEL.get(c.type, c.type.value)}: {c.amount} ₽ (оплачено {c.paid_amount} ₽)")
    num_buttons = [InlineKeyboardButton(text=str(i), callback_data=f"ccorr:{c.id}") for i, c in enumerate(page, start=offset + 1)]
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    nav = []
    if offset:
        nav.append(InlineKeyboardButton(text="◀️ Пред. стр.", callback_data=f"lchg:{lease_id}:{_period_code(period)}:{offset - page_size}"))
    if offset + page_size < len(charges):
        nav.append(InlineKeyboardButton(text="След. стр. ▶️", callback_data=f"lchg:{lease_id}:{_period_code(period)}:{offset + page_size}"))
    if nav:
        rows.append(nav)
    rows.append([
        InlineKeyboardButton(text="◀️ Пред. месяц", callback_data=f"lchg:{lease_id}:{_period_code(_shift_month(period, -1))}"),
        InlineKeyboardButton(text="След. месяц ▶️", callback_data=f"lchg:{lease_id}:{_period_code(_shift_month(period, 1))}"),
    ])
    rows.append([InlineKeyboardButton(text="◀️ К договору", callback_data=f"lpick:{lease_id}")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("ccorr:"))
async def charge_correct_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.update_data(entity_type="charge", entity_id=int(callback.data.split(":", 1)[1]))
    await state.set_state(AdjustFSM.amount)
    await edit_or_send(callback.message, "Введите новую сумму начисления, ₽:", reply_markup=cancel_kb())
    await callback.answer()


@router.message(AdjustFSM.amount)
async def adjust_amount(message: Message, state: FSMContext) -> None:
    amount = _parse_amount(message.text)
    if amount is None or amount < 0:
        await wiz_reply(message, "❌ Введите неотрицательную сумму. Повторите:", reply_markup=cancel_kb())
        return
    await state.update_data(new_amount=str(amount))
    await state.set_state(AdjustFSM.reason)
    await wiz_reply(message, "Укажите причину корректировки:", reply_markup=cancel_kb())


@router.message(AdjustFSM.reason)
async def adjust_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        user = (
            await session.execute(select(User).where(User.tg_id == message.from_user.id))
        ).scalar_one_or_none()
        try:
            await adjustment_service.correct_amount(
                session,
                landlord_id=lid,
                user_id=user.id if user else None,
                entity_type=data["entity_type"],
                entity_id=data["entity_id"],
                new_amount=Decimal(data["new_amount"]),
                reason=message.text,
            )
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await state.clear()
            await wiz_reply(message, f"❌ {exc}", reply_markup=main_menu_kb())
            return
    kind = data.get("entity_type")
    await state.clear()
    kb = _expense_menu_kb() if kind == "expense" else main_menu_kb()
    await wiz_reply(message, "✅ Сумма скорректирована (записано в аудит).", reply_markup=kb)


# --- Показания счётчиков (ручной ввод / электричество) --------------------
_PICKER_PAGE = 10


def _picker_page(rows, offset: int):
    total = len(rows)
    offset = max(0, min(offset, ((total - 1) // _PICKER_PAGE) * _PICKER_PAGE if total else 0))
    return rows[offset:offset + _PICKER_PAGE], offset, total


def _picker_navigation(offset: int, total: int, prefix: str) -> list[InlineKeyboardButton]:
    buttons = []
    if offset:
        buttons.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"{prefix}:{offset - _PICKER_PAGE}"))
    if offset + _PICKER_PAGE < total:
        buttons.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"{prefix}:{offset + _PICKER_PAGE}"))
    return buttons


async def _show_readings_picker(callback: CallbackQuery, offset: int) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        if lid is None:
            await edit_or_send(callback.message, "Нет арендодателя.", reply_markup=finance_back_kb())
            await callback.answer()
            return
        rows = (
            await session.execute(
                select(Meter.id, Meter.serial_no, Meter.label, Premises.label)
                .join(Premises, Premises.id == Meter.premises_id)
                .where(Premises.landlord_id == lid)
                .order_by(Meter.id)
            )
        ).all()
    if not rows:
        await edit_or_send(callback.message, "Счётчиков пока нет.", reply_markup=finance_back_kb())
        await callback.answer()
        return
    page, offset, total = _picker_page(rows, offset)
    numbered = [InlineKeyboardButton(text=str(i), callback_data=f"mr:{mid}")
                for i, (mid, serial, label, prem) in enumerate(page, offset + 1)]
    kb_rows = [numbered[i:i + 5] for i in range(0, len(numbered), 5)]
    nav = _picker_navigation(offset, total, "mrpg")
    if nav:
        kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance")])
    banner = _notif_banner(await _tasks_notif_count(callback.from_user.id))
    pages = (total + _PICKER_PAGE - 1) // _PICKER_PAGE
    lines = [banner + f"Выберите счётчик для ввода показаний:\nСтр. {offset // _PICKER_PAGE + 1}/{pages}. Нажмите №:"]
    for i, (mid, serial, label, prem) in enumerate(page, offset + 1):
        name = f"{prem} · {serial or label or ('счётчик ' + str(mid))}".replace("\n", " ")
        lines.append(f"{i}. {escape(name[:99] + '…' if len(name) > 100 else name)}")
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))
    await callback.answer()


@router.callback_query(F.data == "menu:readings")
async def readings_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_readings_picker(callback, 0)


@router.callback_query(F.data.startswith("mrpg:"))
async def readings_picker_page(callback: CallbackQuery, state: FSMContext) -> None:
    await _show_readings_picker(callback, int(callback.data.split(":", 1)[1]))


@router.callback_query(F.data.startswith("mr:"))
async def reading_pick(callback: CallbackQuery, state: FSMContext) -> None:
    meter_id = int(callback.data.split(":", 1)[1])
    await state.update_data(meter_id=meter_id)
    await state.set_state(ReadingFSM.value)
    async with async_session_factory() as session:
        last = (await session.execute(
            select(MeterReading).where(MeterReading.meter_id == meter_id)
            .order_by(MeterReading.period.desc()).limit(1)
        )).scalars().first()
    if last is not None:
        current = (
            f"Последнее показание: <b>{last.curr_value}</b> за {last.period.strftime('%m.%Y')} "
            f"(расход {last.consumption} кВт·ч).\n"
        )
    else:
        current = (
            "Показаний ещё нет. Первое показание станет <b>начальным</b>: расход от него "
            "считается со следующего месяца.\n"
        )
    await edit_or_send(callback.message,
        current +
        "Введите период и текущие показания в формате: ММ.ГГГГ значение\n"
        "Пример: 04.2026 15350",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.message(ReadingFSM.value)
async def reading_save(message: Message, state: FSMContext) -> None:
    parts = message.text.split()
    if len(parts) != 2:
        await wiz_reply(message, "❌ Формат: ММ.ГГГГ значение. Повторите:", reply_markup=cancel_kb())
        return
    try:
        month, year = parts[0].split(".")
        period = date(int(year), int(month), 1)
    except (ValueError, IndexError):
        await wiz_reply(message, "❌ Неверный период (ММ.ГГГГ). Повторите:", reply_markup=cancel_kb())
        return
    curr = _parse_amount(parts[1])
    if curr is None or curr < 0:
        await wiz_reply(message, "❌ Неверное значение показаний. Повторите:", reply_markup=cancel_kb())
        return

    data = await state.get_data()
    async with async_session_factory() as session:
        meter = await session.get(Meter, data["meter_id"])
        if meter is None:
            await state.clear()
            await wiz_reply(message, "❌ Счётчик не найден.", reply_markup=main_menu_kb())
            return
        try:
            reading = await reading_service.upsert_reading(
                session, meter, period=period, curr_value=curr, source=DataSource.manual
            )
            await session.flush()
            # Начисление электричества за этот месяц создаётся/пересчитывается сразу;
            # расход следующего месяца считается от этих показаний — пересчитываем и его.
            charges = await billing_service.sync_electricity_charges(
                session, meter.premises_id, period, date.today()
            )
            next_period = await reading_service.next_reading_period(session, meter.id, period)
            if next_period is not None:
                await billing_service.sync_electricity_charges(
                    session, meter.premises_id, next_period, date.today()
                )
            consumption = reading.consumption
            amounts = [c.amount for c in charges]
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await state.clear()
            await wiz_reply(message, f"❌ {exc}", reply_markup=main_menu_kb())
            return
    await state.clear()
    text = f"✅ Показания сохранены. Расход: {consumption} кВт·ч."
    if amounts:
        text += f"\n⚡ Начислено электричество за {period.strftime('%m.%Y')}: {sum(amounts)} ₽."
    elif consumption == 0:
        text += "\nРасход нулевой — начислять нечего (первое показание счётчика считается начальным)."
    else:
        text += "\nАктивного договора на это помещение нет — электричество не начислено."
    await wiz_reply(message, text, reply_markup=main_menu_kb())


# --- Менеджер задач --------------------------------------------------------
def _priority_kb(context: str) -> InlineKeyboardMarkup:
    """Клавиатура выбора приоритета или даты. context: add/edit."""
    rows = [[
        InlineKeyboardButton(text="🔴 1 (3 дня)", callback_data=f"tp:{context}:1"),
        InlineKeyboardButton(text="🟡 2 (7 дней)", callback_data=f"tp:{context}:2"),
        InlineKeyboardButton(text="🟢 3 (25 дней)", callback_data=f"tp:{context}:3"),
    ]]
    rows.append([InlineKeyboardButton(text="📅 На дату", callback_data=f"tp:{context}:date")])
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data="menu:tasks")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _task_cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✖️ Отмена", callback_data="menu:tasks")
    ]])


def _short_html(value: str, limit: int) -> str:
    """Экранирует пользовательский текст и ограничивает его без разрыва HTML-сущностей."""
    parts = []
    size = 0
    for char in value:
        part = escape(char)
        if size + len(part) > limit - 1:
            return "".join(parts) + "…"
        parts.append(part)
        size += len(part)
    return "".join(parts)


def _due_human(due) -> str:
    """Человекочитаемый остаток до срока: реальные дни, а не «окно приоритета»."""
    if due is None:
        return "без срока"
    days = (due - date.today()).days
    if days > 0:
        return f"осталось {days} дн."
    if days == 0:
        return "сегодня"
    return f"просрочено на {-days} дн."


def _task_line(idx: int, t) -> str:
    due = t.due_date.strftime("%d.%m.%Y") if t.due_date else "—"
    icon = task_service.due_color_icon(t.due_date)
    return (f"{idx}. {icon} {_short_html(t.title, 80)} · "
            f"{_short_html(_assignee_label(t.assignee), 35)} · до {due} ({_due_human(t.due_date)})")


def _task_card_text(t) -> str:
    """Текст карточки задачи (цвет — по остатку дней, категория — отдельной строкой)."""
    due = t.due_date.strftime("%d.%m.%Y") if t.due_date else "—"
    icon = task_service.due_color_icon(t.due_date)
    return (
        f"<b>Задача</b>\n{icon} {_short_html(t.title, 2500)}\n"
        f"Категория: {task_service.PRIORITY_TEXT.get(t.priority, '')}\n"
        f"Адресат: {_short_html(_assignee_label(t.assignee), 350)}\n"
        f"Срок: {due} ({_due_human(t.due_date)}) · статус: {t.status.value}"
    )


def _task_card_kb(t, back_cb: str = "tasks:edit") -> InlineKeyboardMarkup:
    """Клавиатура карточки задачи; back_cb задаёт, куда ведёт «Назад»."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Выполнено", callback_data=f"taskdone:{t.id}"),
         InlineKeyboardButton(text="🗑 Удалить", callback_data=f"taskdel:{t.id}")],
        [InlineKeyboardButton(text="🏷 Категория", callback_data=f"taskcat:{t.id}"),
         InlineKeyboardButton(text="📅 Дата", callback_data=f"taskdate:{t.id}")],
        [InlineKeyboardButton(text="✏️ Текст", callback_data=f"taskedit:{t.id}"),
         InlineKeyboardButton(text="👤 Адресат", callback_data=f"taskasg:{t.id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data=back_cb)],
    ])


@router.callback_query(F.data == "menu:tasks")
@router.callback_query(F.data.startswith("tasks:refresh:"))
async def tasks_menu(callback: CallbackQuery, state: FSMContext) -> None:
    """Открывает список и помечает уведомления этого арендодателя прочитанными."""
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        if lid:
            await task_service.mark_all_task_notifications_read(session, lid)
            await session.commit()
    refresh = callback.data.startswith("tasks:refresh:")
    offset = int(callback.data.split(":")[2]) if refresh else 0
    await _render_tasks_list(callback.message, callback.from_user.id, offset)
    await callback.answer("Обновлено" if refresh else None)


# --- Входящие уведомления по задачам ---------------------------------------
_NOTIF_PAGE = 20


@router.callback_query(F.data == "tasks:notif")
async def tasks_notifications(callback: CallbackQuery, state: FSMContext) -> None:
    """Список непрочитанных уведомлений по задачам + кнопки-номера для действий."""
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        notifs = await task_service.list_task_notifications(session, lid) if lid else []
        # Подтягиваем задачи для отображения (название, срок, цвет).
        items = []
        for n in notifs[:_NOTIF_PAGE]:
            t = await task_service.get_task(session, n.related_task_id) if n.related_task_id else None
            items.append((n, t))

    lines = ["<b>🔔 Уведомления по задачам</b>"]
    if not notifs:
        lines.append("— нет непрочитанных уведомлений")
    else:
        lines.append(f"<i>{task_service.DUE_COLOR_LEGEND}</i>")
        for i, (n, t) in enumerate(items, start=1):
            if t is not None:
                icon = task_service.due_color_icon(t.due_date)
                due = t.due_date.strftime("%d.%m.%Y") if t.due_date else "—"
                lines.append(f"{i}. {icon} {t.title} · до {due} ({_due_human(t.due_date)})")
            else:
                lines.append(f"{i}. {n.subject or 'Уведомление'} · <i>задача удалена</i>")
        if len(notifs) > _NOTIF_PAGE:
            lines.append(f"… и ещё {len(notifs) - _NOTIF_PAGE}.")

    num_buttons = [
        InlineKeyboardButton(text=str(i), callback_data=f"npick:{n.id}")
        for i, (n, _t) in enumerate(items, start=1)
    ]
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    if notifs:
        rows.append([InlineKeyboardButton(text="✅ Прочитать все", callback_data="tasks:notif:readall")])
    rows.append([InlineKeyboardButton(text="◀️ К задачам", callback_data="menu:tasks")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data == "tasks:notif:readall")
async def tasks_notifications_read_all(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        n = await task_service.mark_all_task_notifications_read(session, lid) if lid else 0
        await session.commit()
    await callback.answer(f"Прочитано: {n}")
    await tasks_notifications(callback, state)


@router.callback_query(F.data.startswith("npick:"))
async def notification_pick(callback: CallbackQuery, state: FSMContext) -> None:
    """Открывает уведомление: помечает прочитанным и показывает карточку задачи."""
    await state.clear()
    nid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        notif = await task_service.get_notification(session, nid)
        if notif is None:
            await callback.answer("Уведомление не найдено", show_alert=True)
            return
        await task_service.mark_notification_read(session, nid)
        t = await task_service.get_task(session, notif.related_task_id) if notif.related_task_id else None
        await session.commit()
    await callback.answer("Прочитано")
    if t is None:
        text = (
            f"<b>🔔 Уведомление</b>\n{notif.subject or ''}\n{notif.body or ''}\n\n"
            "<i>Задача не найдена (возможно, удалена).</i>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ К уведомлениям", callback_data="tasks:notif")]])
        await edit_or_send(callback.message, text, reply_markup=kb)
        return
    await edit_or_send(callback.message, _task_card_text(t), reply_markup=_task_card_kb(t, back_cb="tasks:notif"))


@router.callback_query(F.data == "tasks:recent")
async def tasks_recent(callback: CallbackQuery, state: FSMContext) -> None:
    # Старые кнопки в уже отправленных сообщениях продолжают работать.
    await tasks_menu(callback, state)


# Сколько задач показываем на одной странице редактирования
_TASKS_PAGE = 20


async def _render_tasks_list(message: Message, tg_id: int, offset: int = 0, *, wizard: bool = False) -> None:
    """Показывает страницу открытых задач в текущей панели чата."""
    async with async_session_factory() as session:
        lid = await _landlord_id(session, tg_id)
        tasks = await task_service.list_tasks(session, lid) if lid else []

    total = len(tasks)
    offset = max(0, min(offset, (total - 1) // _TASKS_PAGE * _TASKS_PAGE if total else 0))
    page = tasks[offset:offset + _TASKS_PAGE]
    lines = ["<b>📝 Задачи</b>", f"<i>{task_service.DUE_COLOR_LEGEND}</i>"]
    if not tasks:
        lines.append("— нет открытых задач")
    else:
        page_no = offset // _TASKS_PAGE + 1
        pages_total = (total + _TASKS_PAGE - 1) // _TASKS_PAGE
        lines.append(f"Стр. {page_no}/{pages_total}. Нажмите номер задачи:")
        lines.extend(_task_line(i, t) for i, t in enumerate(page, start=offset + 1))

    buttons = [InlineKeyboardButton(text=str(offset + i), callback_data=f"tpick:{t.id}")
               for i, t in enumerate(page, start=1)]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"tasks:editp:{offset - _TASKS_PAGE}"))
    if offset + _TASKS_PAGE < total:
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"tasks:editp:{offset + _TASKS_PAGE}"))
    if nav:
        rows.append(nav)
    rows.extend([
        [InlineKeyboardButton(text="➕ Задача", callback_data="task_add"),
         InlineKeyboardButton(text="➕ Списком", callback_data="task_bulk")],
        [InlineKeyboardButton(text="🔄 Обновить", callback_data=f"tasks:refresh:{offset}"),
         InlineKeyboardButton(text="✅ Выполненные", callback_data="tasks:done")],
        [InlineKeyboardButton(text="◀️ В меню", callback_data="nav:home")],
    ])
    reply = wiz_reply if wizard else edit_or_send
    await reply(message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "tasks:edit")
@router.callback_query(F.data.startswith("tasks:editp:"))
async def tasks_edit_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    offset = int(callback.data.split(":")[2]) if callback.data.startswith("tasks:editp:") else 0
    await _render_tasks_list(callback.message, callback.from_user.id, offset)
    await callback.answer()


@router.callback_query(F.data.startswith("tpick:"))
async def task_pick(callback: CallbackQuery, state: FSMContext) -> None:
    """Карточка выбранной задачи с действиями и кнопкой «Назад»."""
    await state.clear()
    task_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        t = await task_service.get_task(session, task_id)
    if t is None:
        await callback.answer("Задача не найдена", show_alert=True)
        return
    await edit_or_send(callback.message, _task_card_text(t), reply_markup=_task_card_kb(t, back_cb="tasks:edit"))
    await callback.answer()


# Добавление одной задачи
@router.callback_query(F.data == "task_add")
async def task_add_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(TaskFSM.add_title)
    await edit_or_send(callback.message, "Введите текст задачи:", reply_markup=_task_cancel_kb())
    await callback.answer()


@router.message(TaskFSM.add_title)
async def task_add_title(message: Message, state: FSMContext) -> None:
    title = message.text.strip()
    if not title:
        await wiz_reply(message, "❌ Текст задачи не может быть пустым. Повторите:", reply_markup=_task_cancel_kb())
        return
    await state.update_data(title=title)
    await state.set_state(TaskFSM.add_assignee)
    await wiz_reply(message, "Кому поставить задачу?", reply_markup=_assignee_kb("asg"))


async def _ask_priority(message: Message) -> None:
    await wiz_reply(message, 
        "Выберите приоритет (задаёт срок) или «На дату»:",
        reply_markup=_priority_kb("add"),
    )


@router.callback_query(TaskFSM.add_assignee, F.data.startswith("asg:"))
async def task_add_assignee(callback: CallbackQuery, state: FSMContext) -> None:
    code = callback.data.split(":", 1)[1]
    if code == "text":
        await state.set_state(TaskFSM.add_assignee_text)
        await edit_or_send(callback.message, "Введите имя адресата:", reply_markup=_task_cancel_kb())
        await callback.answer()
        return
    assignee = None if code == "none" else _ASSIGNEES.get(code)
    await state.update_data(assignee=assignee)
    await state.set_state(TaskFSM.add_priority)
    await _ask_priority(callback.message)
    await callback.answer()


@router.message(TaskFSM.add_assignee_text)
async def task_add_assignee_text(message: Message, state: FSMContext) -> None:
    name = message.text.strip()
    if not name:
        await wiz_reply(message, "❌ Имя не может быть пустым. Повторите:", reply_markup=_task_cancel_kb())
        return
    await state.update_data(assignee=name)
    await state.set_state(TaskFSM.add_priority)
    await _ask_priority(message)


async def _create_task(state, *, priority, due_date, user_tg_id) -> str:
    """Создаёт задачу из данных мастера; возвращает срок строкой (общий код для приоритета/даты)."""
    data = await state.get_data()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, user_tg_id)
        user = (await session.execute(select(User).where(User.tg_id == user_tg_id))).scalar_one_or_none()
        task = await task_service.create_task(
            session, landlord_id=lid, title=data["title"], priority=priority,
            due_date=due_date, created_by_id=user.id if user else None,
            assignee=data.get("assignee"),
        )
        await session.flush()
        due_str = task.due_date.strftime("%d.%m.%Y")
        await session.commit()
    await state.clear()
    return due_str


@router.callback_query(TaskFSM.add_priority, F.data == "tp:add:date")
async def task_add_pick_date(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(TaskFSM.add_date)
    await edit_or_send(callback.message, "Введите дату задачи в формате ДД.ММ.ГГГГ:", reply_markup=_task_cancel_kb())
    await callback.answer()


@router.message(TaskFSM.add_date)
async def task_add_date(message: Message, state: FSMContext) -> None:
    due = _parse_date(message.text)
    if due is None:
        await wiz_reply(message, "❌ Формат ДД.ММ.ГГГГ. Повторите:", reply_markup=_task_cancel_kb())
        return
    due_str = await _create_task(
        state, priority=task_service.TaskPriority.medium, due_date=due, user_tg_id=message.from_user.id
    )
    await _render_tasks_list(message, message.from_user.id, wizard=True)


@router.callback_query(TaskFSM.add_priority, F.data.startswith("tp:add:"))
async def task_add_priority(callback: CallbackQuery, state: FSMContext) -> None:
    priority = task_service.NUM_PRIORITY[int(callback.data.split(":")[2])]
    due_str = await _create_task(
        state, priority=priority, due_date=None, user_tg_id=callback.from_user.id
    )
    await _render_tasks_list(callback.message, callback.from_user.id)
    await callback.answer(f"✅ Задача добавлена. Срок: {due_str}")


# Добавление списком (приоритет/дата — в конце каждой строки)
@router.callback_query(F.data == "task_bulk")
async def task_bulk_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(TaskFSM.bulk_titles)
    await edit_or_send(callback.message, 
        "Пришлите задачи списком — по одной на строку.\n"
        "В конце строки укажите приоритет <b>1</b>/<b>2</b>/<b>3</b> или дату <b>ДД.ММ.ГГГГ</b>.\n"
        "Если ничего не указано — приоритет 2.\n\n"
        "Пример:\n"
        "<code>Позвонить электрику 1\n"
        "Уборка территории 3\n"
        "Вывоз камней литера А 15.12.2026</code>",
        reply_markup=_task_cancel_kb(),
    )
    await callback.answer()


@router.message(TaskFSM.bulk_titles)
async def task_bulk_save(message: Message, state: FSMContext) -> None:
    lines = [ln for ln in message.text.splitlines() if ln.strip()]
    if not lines:
        await wiz_reply(message, "❌ Пусто. Пришлите задачи по одной на строку:", reply_markup=_task_cancel_kb())
        return
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        created = await task_service.create_tasks_from_lines(
            session, landlord_id=lid, lines=lines,
            created_by_id=user.id if user else None,
        )
        await session.commit()
    await state.clear()
    await _render_tasks_list(message, message.from_user.id, wizard=True)


# Редактирование
@router.callback_query(F.data.startswith("taskedit:"))
async def task_edit_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    title = await _task_title(tid)
    await state.update_data(edit_id=tid)
    await state.set_state(TaskFSM.edit_title)
    await edit_or_send(
        callback.message,
        f"Задача: «{_short_html(title, 1000)}»\nВведите новый текст:",
        reply_markup=_task_cancel_kb(),
    )
    await callback.answer()


@router.message(TaskFSM.edit_title)
async def task_edit_title(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text:
        await wiz_reply(message, "❌ Текст задачи не может быть пустым. Повторите:", reply_markup=_task_cancel_kb())
        return
    data = await state.get_data()
    async with async_session_factory() as session:
        await task_service.update_task(session, data["edit_id"], title=text)
        await session.commit()
    await state.clear()
    await _open_task_card(message, data["edit_id"], wizard=True)


async def _task_title(task_id: int) -> str:
    """Название задачи для подписи в мастерах редактирования."""
    async with async_session_factory() as session:
        t = await task_service.get_task(session, task_id)
    return t.title if t else f"#{task_id}"


# Смена категории (из карточки задачи)
@router.callback_query(F.data.startswith("taskcat:"))
async def task_reassign_category(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    title = await _task_title(tid)
    await state.update_data(edit_id=tid)
    await state.set_state(TaskFSM.edit_priority)
    await edit_or_send(
        callback.message,
        f"Задача: «{_short_html(title, 1000)}»\nНовая категория (приоритет/срок):",
        reply_markup=_priority_kb("edit"),
    )
    await callback.answer()


# Перенос на дату (из карточки задачи)
@router.callback_query(F.data.startswith("taskdate:"))
async def task_reassign_date(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    title = await _task_title(tid)
    await state.update_data(edit_id=tid)
    await state.set_state(TaskFSM.edit_date)
    await edit_or_send(
        callback.message,
        f"Задача: «{_short_html(title, 1000)}»\nНовая дата в формате ДД.ММ.ГГГГ:",
        reply_markup=_task_cancel_kb(),
    )
    await callback.answer()


@router.callback_query(TaskFSM.edit_priority, F.data == "tp:edit:date")
async def task_edit_pick_date(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(TaskFSM.edit_date)
    await edit_or_send(callback.message, "Новая дата задачи в формате ДД.ММ.ГГГГ:", reply_markup=_task_cancel_kb())
    await callback.answer()


@router.message(TaskFSM.edit_date)
async def task_edit_date(message: Message, state: FSMContext) -> None:
    due = _parse_date(message.text)
    if due is None:
        await wiz_reply(message, "❌ Формат ДД.ММ.ГГГГ. Повторите:", reply_markup=_task_cancel_kb())
        return
    data = await state.get_data()
    async with async_session_factory() as session:
        await task_service.set_due_date(session, data["edit_id"], due)
        await session.commit()
    await state.clear()
    await _open_task_card(message, data["edit_id"], wizard=True)


@router.callback_query(TaskFSM.edit_priority, F.data.startswith("tp:edit:"))
async def task_edit_priority(callback: CallbackQuery, state: FSMContext) -> None:
    priority = task_service.NUM_PRIORITY[int(callback.data.split(":")[2])]
    data = await state.get_data()
    async with async_session_factory() as session:
        await task_service.update_task(session, data["edit_id"], priority=priority)
        await session.commit()
    await state.clear()
    await _open_task_card(callback.message, data["edit_id"])
    await callback.answer("✅ Задача изменена")


# Удаление и выполнение
@router.callback_query(F.data.startswith("taskdel:"))
async def task_delete(callback: CallbackQuery) -> None:
    task_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        await task_service.mark_task_notifications_read(session, task_id)
        await task_service.delete_task(session, task_id)
        await session.commit()
    await callback.answer("Задача удалена")
    _back = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ К списку задач", callback_data="tasks:edit")]])
    try:
        await callback.message.edit_text("🗑 Задача удалена.", reply_markup=_back)
    except Exception:
        await edit_or_send(callback.message, "🗑 Задача удалена.", reply_markup=_back)


@router.callback_query(F.data.startswith("taskdone:"))
async def task_done(callback: CallbackQuery) -> None:
    task_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        await task_service.mark_done(session, task_id)
        await task_service.mark_task_notifications_read(session, task_id)
        await session.commit()
    await callback.answer("✅ Задача выполнена")
    _back = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ К списку задач", callback_data="tasks:edit")]])
    try:
        await callback.message.edit_text("✅ Задача отмечена выполненной.", reply_markup=_back)
    except Exception:
        await edit_or_send(callback.message, "✅ Задача отмечена выполненной.", reply_markup=_back)


# --- Редактирование адресата задачи ---------------------------------------
@router.callback_query(F.data.startswith("taskasg:"))
async def task_edit_assignee_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    await edit_or_send(callback.message, "Кому адресовать задачу?", reply_markup=_assignee_kb(f"easg:{tid}"))
    await callback.answer()


@router.callback_query(F.data.startswith("easg:"))
async def task_edit_assignee_set(callback: CallbackQuery, state: FSMContext) -> None:
    _, raw_tid, code = callback.data.split(":")
    tid = int(raw_tid)
    if code == "text":
        await state.update_data(edit_id=tid)
        await state.set_state(TaskFSM.edit_assignee_text)
        await edit_or_send(callback.message, "Введите имя адресата:", reply_markup=_task_cancel_kb())
        await callback.answer()
        return
    assignee = None if code == "none" else _ASSIGNEES.get(code)
    async with async_session_factory() as session:
        await task_service.update_task(session, tid, assignee=assignee)
        await session.commit()
    await callback.answer("Адресат обновлён")
    await _open_task_card(callback.message, tid)


@router.message(TaskFSM.edit_assignee_text)
async def task_edit_assignee_text(message: Message, state: FSMContext) -> None:
    name = message.text.strip()
    if not name:
        await wiz_reply(message, "❌ Имя не может быть пустым. Повторите:", reply_markup=_task_cancel_kb())
        return
    data = await state.get_data()
    async with async_session_factory() as session:
        await task_service.update_task(session, data["edit_id"], assignee=name)
        await session.commit()
    await state.clear()
    await _open_task_card(message, data["edit_id"], wizard=True)


async def _open_task_card(message: Message, task_id: int, *, wizard: bool = False) -> None:
    """Перерисовывает карточку задачи (после правки адресата)."""
    async with async_session_factory() as session:
        t = await task_service.get_task(session, task_id)
    reply = wiz_reply if wizard else edit_or_send
    if t is None:
        await reply(message, "Задача не найдена.", reply_markup=_task_cancel_kb())
        return
    await reply(message, _task_card_text(t), reply_markup=_task_card_kb(t, back_cb="tasks:edit"))


# --- Выполненные задачи ----------------------------------------------------
def _task_done_date(t) -> str:
    """Показывает дату выполнения в часовом поясе бота; для старых задач — изменение."""
    stamp = t.completed_at or t.updated_at
    if stamp is None:
        return "дата неизвестна"
    if stamp.tzinfo is None:  # SQLite хранит UTC без информации о часовом поясе.
        stamp = stamp.replace(tzinfo=timezone.utc)
    local_date = stamp.astimezone(ZoneInfo(get_settings().timezone)).strftime("%d.%m.%Y")
    return f"выполнена {local_date}" if t.completed_at else f"изменена {local_date}"


@router.callback_query(F.data == "tasks:done")
@router.callback_query(F.data.startswith("tasks:donep:"))
async def tasks_done_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    offset = int(callback.data.split(":")[2]) if callback.data.startswith("tasks:donep:") else 0
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        tasks = await task_service.list_done_tasks(session, lid) if lid else []
    total = len(tasks)
    offset = max(0, min(offset, (total - 1) // _TASKS_PAGE * _TASKS_PAGE if total else 0))
    page = tasks[offset:offset + _TASKS_PAGE]
    lines = ["<b>✅ Выполненные задачи</b> (нажмите номер для удаления):"]
    if not tasks:
        lines.append("— пусто")
    else:
        lines.append(f"Стр. {offset // _TASKS_PAGE + 1}/{(total + _TASKS_PAGE - 1) // _TASKS_PAGE}")
    for i, t in enumerate(page, start=offset + 1):
        lines.append(f"{i}. {_short_html(t.title, 80)} · {_short_html(_assignee_label(t.assignee), 35)} · {_task_done_date(t)}")
    buttons = [InlineKeyboardButton(text=str(i), callback_data=f"tddel:{t.id}")
               for i, t in enumerate(page, start=offset + 1)]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"tasks:donep:{offset - _TASKS_PAGE}"))
    if offset + _TASKS_PAGE < total:
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"tasks:donep:{offset + _TASKS_PAGE}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="◀️ К задачам", callback_data="menu:tasks")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("tddel:"))
async def task_done_delete(callback: CallbackQuery, state: FSMContext) -> None:
    task_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        await task_service.delete_task(session, task_id)
        await session.commit()
    await tasks_done_list(callback, state)


# --- Ручная отметка оплаты от арендатора -----------------------------------
async def _show_payment_picker(callback: CallbackQuery, offset: int) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        rows = (await session.execute(
            select(Lease.id, Lease.contract_no, Tenant.name)
            .join(Tenant, Tenant.id == Lease.tenant_id)
            .where(Tenant.landlord_id == lid, Lease.status == LeaseStatus.active)
            .order_by(Lease.id)
        )).all() if lid else []
    if not rows:
        await edit_or_send(callback.message, "Активных договоров нет.", reply_markup=finance_back_kb())
        await callback.answer()
        return
    page, offset, total = _picker_page(rows, offset)
    numbered = [InlineKeyboardButton(text=str(i), callback_data=f"pm:{lease_id}")
                for i, (lease_id, contract, name) in enumerate(page, offset + 1)]
    kb_rows = [numbered[i:i + 5] for i in range(0, len(numbered), 5)]
    nav = _picker_navigation(offset, total, "pmpg")
    if nav:
        kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance")])
    banner = _notif_banner(await _tasks_notif_count(callback.from_user.id))
    pages = (total + _PICKER_PAGE - 1) // _PICKER_PAGE
    lines = [banner + f"Выберите договор для отметки оплаты:\nСтр. {offset // _PICKER_PAGE + 1}/{pages}. Нажмите №:"]
    for i, (lease_id, contract, name) in enumerate(page, offset + 1):
        label = f"{name} · №{contract}".replace("\n", " ")
        lines.append(f"{i}. {escape(label[:99] + '…' if len(label) > 100 else label)}")
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))
    await callback.answer()


def _income_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Рента ежемесячная", callback_data="income:rent")],
        [InlineKeyboardButton(text="⚡ Электричество", callback_data="income:electricity")],
        [InlineKeyboardButton(text="💰 Произвольная сумма", callback_data="income:cash")],
        [InlineKeyboardButton(text="👥 По арендаторам", callback_data="income:tenants")],
        [InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance")],
    ])


@router.callback_query(F.data == "menu:pay")
async def payment_manual_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await edit_or_send(callback.message, "<b>💰 Поступления</b> — выберите способ:", reply_markup=_income_menu_kb())
    await callback.answer()


async def _income_leases(session, landlord_id: int, period: date):
    return (await session.execute(
        select(Lease, Tenant.name, Premises.label)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .join(Premises, Premises.id == Lease.premises_id)
        .where(Tenant.landlord_id == landlord_id, Lease.status == LeaseStatus.active,
               Lease.contract_date <= date.today())
        .order_by(Tenant.name, Lease.id)
    )).all()


async def _show_unpaid_income(callback: CallbackQuery, kind: str, period: date, offset: int, notice: str = "") -> None:
    charge_type = ChargeType.rent if kind == "rent" else ChargeType.electricity
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        leases = await _income_leases(session, lid, period) if lid else []
        ids = [lease.id for lease, _, _ in leases]
        charges = (await session.execute(select(Charge).where(
            Charge.lease_id.in_(ids), Charge.period == period, Charge.type == charge_type
        ))).scalars().all() if ids else []
        by_lease = {}
        for charge in charges:
            by_lease.setdefault(charge.lease_id, []).append(charge)
        unpaid = []
        for lease, tenant, premises in leases:
            if (lease.start_date or lease.contract_date) > date.today() or (lease.end_date and lease.end_date < period):
                continue
            if billing_service.period_start(lease.start_date or lease.contract_date) > period:
                continue
            found = by_lease.get(lease.id, [])
            balance = sum((max(c.amount - c.paid_amount, Decimal("0")) for c in found), Decimal("0"))
            if found and balance <= 0:
                continue
            if not found and kind == "rent":
                balance = lease.rent_amount
                if balance <= 0:
                    continue
            unpaid.append((lease, tenant, premises, balance if found or kind == "rent" else None))
    page, offset, total = _picker_page(unpaid, offset)
    title = "Рента" if kind == "rent" else "Электричество"
    lines = [notice + f"<b>{title} за {period:%m.%Y}</b>\nНе оплачено: {total}. Нажмите номер арендатора:"]
    buttons = []
    for i, (lease, tenant, premises, balance) in enumerate(page, offset + 1):
        label = escape(f"{tenant} · {premises} · №{lease.contract_no}".replace("\n", " ")[:110])
        amount = f"{balance} ₽" if balance is not None else "сумма не указана"
        lines.append(f"{i}. {label} — {amount}")
        prefix = "incrent" if kind == "rent" else "incelec"
        buttons.append(InlineKeyboardButton(text=str(i), callback_data=f"{prefix}:{lease.id}:{_period_code(period)}:{offset}"))
    if not total:
        lines.append("Все начисления оплачены или активных договоров нет.")
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    nav = _picker_navigation(offset, total, f"incpage:{kind}:{_period_code(period)}")
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="◀️ Поступления", callback_data="menu:pay")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.in_({"income:rent", "income:electricity"}))
async def income_unpaid(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_unpaid_income(callback, callback.data.split(":")[1], billing_service.period_start(date.today()), 0)


@router.callback_query(F.data.startswith("incpage:"))
async def income_unpaid_page(callback: CallbackQuery, state: FSMContext) -> None:
    _, kind, code, offset = callback.data.split(":")
    if kind not in ("rent", "electricity") or _period_from_code(code) != billing_service.period_start(date.today()):
        await callback.answer("Откройте список заново", show_alert=True)
        return
    await _show_unpaid_income(callback, kind, _period_from_code(code), int(offset))


@router.callback_query(F.data.startswith("incrent:"))
async def income_rent_mark(callback: CallbackQuery, state: FSMContext) -> None:
    _, lease_text, code, offset = callback.data.split(":")
    period = _period_from_code(code)
    if period != billing_service.period_start(date.today()):
        await callback.answer("Откройте список заново", show_alert=True)
        return
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        lease = await _owned_lease(session, int(lease_text), lid)
        if not lease or (lease.start_date or lease.contract_date) > date.today() or (lease.end_date and lease.end_date < period):
            await callback.answer("Договор не найден", show_alert=True)
            return
        # Блокируем договор: повторные нажатия не создают два начисления и платёж.
        await session.execute(select(Lease.id).where(Lease.id == lease.id).with_for_update())
        charge = await billing_service.create_rent_charge(session, lease, period)
        await session.flush()
        user = (await session.execute(select(User).where(User.tg_id == callback.from_user.id))).scalar_one_or_none()
        outstanding = await payment_service.pay_period(session, lease.id, period, confirmed_by_id=user.id if user else None, today=date.today(), charge_type=ChargeType.rent)
        if outstanding <= 0:
            await callback.answer("Рента уже отмечена", show_alert=True)
            return
        await session.commit()
    await state.clear()
    await _show_unpaid_income(callback, "rent", period, int(offset), f"✅ Рента отмечена: {outstanding} ₽.\n\n")


async def _show_income_tenants(callback: CallbackQuery, offset: int) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        tenants = (await session.execute(select(Tenant.id, Tenant.name).where(Tenant.landlord_id == lid).order_by(Tenant.name, Tenant.id))).all() if lid else []
    page, offset, total = _picker_page(tenants, offset)
    lines = ["<b>По арендаторам</b> — выберите арендатора:"]
    buttons = []
    for i, (tenant_id, name) in enumerate(page, offset + 1):
        lines.append(f"{i}. {escape(name.replace(chr(10), ' ')[:110])}")
        buttons.append(InlineKeyboardButton(text=str(i), callback_data=f"inctenant:{tenant_id}"))
    if not total:
        lines.append("Арендаторов пока нет.")
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    nav = _picker_navigation(offset, total, "inctenants")
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="◀️ Поступления", callback_data="menu:pay")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data == "income:tenants")
async def income_tenants(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_income_tenants(callback, 0)


@router.callback_query(F.data.startswith("inctenants:"))
async def income_tenants_page(callback: CallbackQuery, state: FSMContext) -> None:
    await _show_income_tenants(callback, int(callback.data.split(":")[1]))


@router.callback_query(F.data.startswith("inctenant:"))
async def income_tenant_pick(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    tenant_id = int(parts[1])
    offset = int(parts[2]) if len(parts) > 2 else 0
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id, Tenant.landlord_id == lid))).scalar_one_or_none()
        if tenant is None:
            await callback.answer("Арендатор не найден", show_alert=True)
            return
        leases = (await session.execute(select(Lease.id, Lease.contract_no, Premises.label, Lease.status).join(Premises, Premises.id == Lease.premises_id).where(Lease.tenant_id == tenant_id).order_by(Lease.id))).all()
    if len(leases) == 1:
        await _show_charge_picker(callback, leases[0][0], 0)
        return
    page, offset, total = _picker_page(leases, offset)
    rows = [[InlineKeyboardButton(text=f"{label[:30]} · №{contract[:20]}" + (" (завершён)" if status == LeaseStatus.ended else ""), callback_data=f"pm:{lease_id}")] for lease_id, contract, label, status in page]
    nav = _picker_navigation(offset, total, f"inctenant:{tenant_id}")
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="◀️ К арендаторам", callback_data="income:tenants")])
    text = f"<b>{escape(tenant.name)}</b> — выберите договор:" if leases else f"<b>{escape(tenant.name)}</b>: договоров нет."
    await edit_or_send(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data == "income:cash")
async def income_cash_start(callback: CallbackQuery, state: FSMContext) -> None:
    period = billing_service.period_start(date.today())
    await state.clear()
    await state.update_data(period=_period_code(period))
    await state.set_state(IncomeFSM.cash)
    await edit_or_send(callback.message, f"Введите сумму поступления без арендатора за {period:%m.%Y}, ₽:", reply_markup=cancel_kb())
    await callback.answer()


def _valid_income_amount(text: str | None) -> Decimal | None:
    amount = _parse_amount(text or "")
    if amount is None or not amount.is_finite() or amount <= 0 or amount > Decimal("9999999999.99") or amount.as_tuple().exponent < -2:
        return None
    return amount


@router.message(IncomeFSM.cash)
async def income_cash_save(message: Message, state: FSMContext) -> None:
    amount = _valid_income_amount(message.text)
    if amount is None:
        await wiz_reply(message, "Введите положительную сумму в рублях с точностью до копеек.", reply_markup=cancel_kb())
        return
    data = await state.get_data()
    period = _period_from_code(data["period"])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        if not lid:
            await wiz_reply(message, "Арендодатель не найден.", reply_markup=main_menu_kb())
            await state.clear()
            return
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        session.add(StandaloneReceipt(landlord_id=lid, period=period, amount=amount, payment_date=date.today(), created_by_id=user.id if user else None))
        await session.commit()
    await state.clear()
    await wiz_reply(message, f"✅ Поступление без арендатора за {period:%m.%Y}: {amount} ₽.", reply_markup=_income_menu_kb())




@router.callback_query(F.data.startswith("incelec:"))
async def income_electricity_start(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        _, lease_text, code, offset = callback.data.split(":")
        lease_id, period = int(lease_text), _period_from_code(code)
        current = billing_service.period_start(date.today())
        if period not in (current, _shift_month(current, -1)):
            raise ValueError
    except ValueError:
        await callback.answer("Откройте список заново", show_alert=True)
        return
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        lease = await _owned_lease(session, lease_id, lid)
        if not lease or billing_service.period_start(lease.start_date or lease.contract_date) > period or (lease.start_date or lease.contract_date) > date.today() or (lease.end_date and lease.end_date < period):
            await callback.answer("Договор не действовал в этом месяце", show_alert=True)
            return
        charges = (await session.execute(select(Charge).where(Charge.lease_id == lease_id, Charge.period == period, Charge.type == ChargeType.electricity))).scalars().all()
        balance = sum((max(c.amount - c.paid_amount, Decimal("0")) for c in charges), Decimal("0"))
        if charges and balance <= 0:
            await callback.answer("Электричество уже оплачено", show_alert=True)
            return
        tenant = await session.get(Tenant, lease.tenant_id)
        tenant_name = escape(tenant.name)
    await state.clear()
    await state.update_data(lease_id=lease_id, period=code)
    await state.set_state(IncomeFSM.electricity)
    hint = f"Начислено к оплате: {balance} ₽. " if charges else "Начисления пока нет. "
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Отмена", callback_data="income:electricity")]])
    await edit_or_send(callback.message, f"⚡ {tenant_name} — электричество за {period:%m.%Y}.\n{hint}Введите сумму поступившей оплаты, ₽:", reply_markup=kb)
    await callback.answer()


@router.message(IncomeFSM.electricity)
async def income_electricity_save(message: Message, state: FSMContext) -> None:
    amount = _valid_income_amount(message.text)
    if amount is None:
        await wiz_reply(message, "Введите положительную сумму в рублях с точностью до копеек.", reply_markup=cancel_kb())
        return
    data = await state.get_data()
    period = _period_from_code(data["period"])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        lease = await _owned_lease(session, data["lease_id"], lid)
        if not lease:
            await state.clear()
            await wiz_reply(message, "Договор не найден.", reply_markup=_income_menu_kb())
            return
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        result = await payment_service.pay_electricity(session, lease, period, amount, confirmed_by_id=user.id if user else None, today=date.today())
        await session.commit()
    await state.clear()
    if result["already_paid"]:
        text = "Электричество уже оплачено, новый платёж не создан."
    else:
        text = f"✅ Оплата электричества за {period:%m.%Y}: {amount} ₽."
        if result["remaining"]:
            text += f" Остаток долга: {result['remaining']} ₽."
        if result["leftover"]:
            text += f" Переплата {result['leftover']} ₽ пока не распределена."
    await wiz_reply(message, text, reply_markup=_income_menu_kb())


@router.callback_query(F.data.startswith("pmpg:"))
async def payment_picker_page(callback: CallbackQuery, state: FSMContext) -> None:
    await _show_payment_picker(callback, int(callback.data.split(":", 1)[1]))


_CHARGE_TYPE_LABEL = {
    ChargeType.rent: "Аренда",
    ChargeType.electricity: "Электричество",
    ChargeType.penalty: "Пеня",
    ChargeType.other: "Прочее",
}


@router.callback_query(F.data.startswith("pm:"))
async def payment_manual_pick(callback: CallbackQuery, state: FSMContext) -> None:
    """После выбора договора — что оплачиваем: конкретное начисление или всю сумму."""
    lease_id = int(callback.data.split(":", 1)[1])
    await state.update_data(lease_id=lease_id)
    period = billing_service.period_start(date.today())
    async with async_session_factory() as session:
        # До-начисляем аренду (и электричество, если есть показания) за текущий месяц,
        # чтобы их можно было отметить оплаченными, даже если начисления ещё не сгенерированы.
        lease = await session.get(Lease, lease_id)
        if lease is not None and lease.status == LeaseStatus.active:
            await billing_service.create_rent_charge(session, lease, period)
            await billing_service.create_electricity_charge(session, lease, period)
            await session.commit()
    await _show_charge_picker(callback, lease_id, 0)


async def _show_charge_picker(callback: CallbackQuery, lease_id: int, offset: int) -> None:
    async with async_session_factory() as session:
        lease = await session.get(Lease, lease_id)
        charges = (await session.execute(
            select(Charge).where(Charge.lease_id == lease_id, Charge.amount > Charge.paid_amount)
            .order_by(Charge.period, Charge.type, Charge.id)
        )).scalars().all()
    page, offset, total = _picker_page(charges, offset)
    numbered = [InlineKeyboardButton(text=str(i), callback_data=f"payc:{c.id}")
                for i, c in enumerate(page, offset + 1)]
    rows = [numbered[i:i + 5] for i in range(0, len(numbered), 5)]
    nav = _picker_navigation(offset, total, f"pcpg:{lease_id}")
    if nav:
        rows.append(nav)
    current = billing_service.period_start(date.today())
    previous = _shift_month(current, -1)
    if lease is not None and lease.status == LeaseStatus.active:
        rows.append([InlineKeyboardButton(text=f"✅ Оплатить {current:%m.%Y}", callback_data=f"paymonth:{lease_id}:{_period_code(current)}")])
        rows.append([InlineKeyboardButton(text=f"✅ Оплатить {previous:%m.%Y}", callback_data=f"paymonth:{lease_id}:{_period_code(previous)}")])
        rows.append([InlineKeyboardButton(text=f"⚡ Электричество {current:%m.%Y}", callback_data=f"incelec:{lease_id}:{_period_code(current)}:0")])
        rows.append([InlineKeyboardButton(text=f"⚡ Электричество {previous:%m.%Y}", callback_data=f"incelec:{lease_id}:{_period_code(previous)}:0")])
    rows.append([InlineKeyboardButton(text="💰 Произвольная сумма по договору", callback_data=f"paylump:{lease_id}")])
    rows.append([InlineKeyboardButton(text="◀️ К арендаторам", callback_data="income:tenants")])
    if total:
        pages = (total + _PICKER_PAGE - 1) // _PICKER_PAGE
        lines = [f"Выберите начисление к оплате или «Произвольная сумма»:\nСтр. {offset // _PICKER_PAGE + 1}/{pages}. Нажмите №:"]
        for i, c in enumerate(page, offset + 1):
            label = _CHARGE_TYPE_LABEL.get(c.type, c.type.value)
            lines.append(f"{i}. {label} {c.period:%m.%Y}: {c.amount - c.paid_amount} ₽")
        hint = "\n".join(lines)
    else:
        hint = "Открытых начислений нет. Можно отметить произвольную сумму:"
    await edit_or_send(callback.message, hint, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def _owned_lease(session, lease_id: int, landlord_id: int | None) -> Lease | None:
    return (await session.execute(select(Lease).join(Tenant, Tenant.id == Lease.tenant_id).where(
        Lease.id == lease_id, Tenant.landlord_id == landlord_id, Lease.status == LeaseStatus.active
    ))).scalar_one_or_none()


@router.callback_query(F.data.startswith("paymonth:"))
async def payment_month_preview(callback: CallbackQuery, state: FSMContext) -> None:
    try:
        _, lease_text, code = callback.data.split(":")
        lease_id, period = int(lease_text), _period_from_code(code)
        current = billing_service.period_start(date.today())
        if period not in (current, _shift_month(current, -1)):
            raise ValueError
    except ValueError:
        await callback.answer("Некорректный месяц", show_alert=True)
        return
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        lease = await _owned_lease(session, lease_id, lid)
        if not lease:
            await callback.answer("Договор не найден", show_alert=True)
            return
        if period < billing_service.period_start(lease.contract_date):
            await callback.answer("Договор ещё не действовал в этом месяце", show_alert=True)
            return
        await billing_service.create_rent_charge(session, lease, period)
        await billing_service.create_electricity_charge(session, lease, period)
        await session.flush()
        charges = (await session.execute(select(Charge).where(Charge.lease_id == lease_id, Charge.period == period, Charge.amount > Charge.paid_amount))).scalars().all()
        total = sum((c.amount - c.paid_amount for c in charges), Decimal("0"))
        details = "\n".join(f"• {_CHARGE_TYPE_LABEL.get(c.type, c.type.value)}: {c.amount - c.paid_amount} ₽" for c in charges)
        await session.commit()
    if total <= 0:
        await callback.answer("За этот месяц всё оплачено", show_alert=True)
        return
    await state.update_data(pay_month_confirm=f"{lease_id}:{code}", pay_month_amount=str(total))
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Подтвердить {total} ₽", callback_data=f"paymonthok:{lease_id}:{code}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data=f"pm:{lease_id}")],
    ])
    await edit_or_send(callback.message, f"Отметить оплату за {_period_ru(period)}?\n{details}\nВсего: {total} ₽", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("paymonthok:"))
async def payment_month_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    _, lease_text, code = callback.data.split(":")
    data = await state.get_data()
    if data.get("pay_month_confirm") != f"{lease_text}:{code}":
        await callback.answer("Выберите месяц заново", show_alert=True)
        return
    lease_id, period = int(lease_text), _period_from_code(code)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        if not await _owned_lease(session, lease_id, lid):
            await callback.answer("Договор не найден", show_alert=True)
            return
        charges = (await session.execute(select(Charge).where(Charge.lease_id == lease_id, Charge.period == period, Charge.amount > Charge.paid_amount).with_for_update())).scalars().all()
        total = sum((c.amount - c.paid_amount for c in charges), Decimal("0"))
        if total != Decimal(data["pay_month_amount"]):
            await state.update_data(pay_month_confirm=None)
            await callback.answer("Сумма изменилась. Выберите месяц заново.", show_alert=True)
            return
        user = (await session.execute(select(User).where(User.tg_id == callback.from_user.id))).scalar_one_or_none()
        paid = await payment_service.pay_period(session, lease_id, period, confirmed_by_id=user.id if user else None, today=date.today())
        await session.commit()
    await state.clear()
    await edit_or_send(callback.message, f"✅ Оплата за {_period_ru(period)} отмечена: {paid} ₽.", reply_markup=main_menu_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("pcpg:"))
async def payment_charge_page(callback: CallbackQuery, state: FSMContext) -> None:
    _, lease_id, offset = callback.data.split(":")
    await _show_charge_picker(callback, int(lease_id), int(offset))


@router.callback_query(F.data.startswith("paylump:"))
async def payment_lump_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(pay_mode="lump", lease_id=int(callback.data.split(":", 1)[1]))
    await state.set_state(PayFSM.amount)
    await edit_or_send(callback.message, "Введите сумму поступившей оплаты, ₽:", reply_markup=cancel_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("payc:"))
async def payment_charge_start(callback: CallbackQuery, state: FSMContext) -> None:
    charge_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        charge = await session.get(Charge, charge_id)
    if charge is None:
        await callback.answer("Начисление не найдено", show_alert=True)
        return
    outstanding = charge.amount - charge.paid_amount
    await state.update_data(pay_mode="charge", charge_id=charge_id)
    await state.set_state(PayFSM.amount)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Оплатить полностью ({outstanding} ₽)", callback_data=f"payfull:{charge_id}")],
        [InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")],
    ])
    label = _CHARGE_TYPE_LABEL.get(charge.type, charge.type.value)
    await edit_or_send(
        callback.message,
        f"Оплата «{label}» за {charge.period.strftime('%m.%Y')} (остаток {outstanding} ₽).\n"
        f"Введите сумму или нажмите «Оплатить полностью»:",
        reply_markup=kb,
    )
    await callback.answer()


async def _finish_charge_payment(message: Message, tg_id: int, state: FSMContext, charge_id: int, amount: Decimal) -> None:
    async with async_session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == tg_id))).scalar_one_or_none()
        charge = await session.get(Charge, charge_id)
        if charge is None:
            await state.clear()
            await wiz_reply(message, "❌ Начисление не найдено.", reply_markup=main_menu_kb())
            return
        label = _CHARGE_TYPE_LABEL.get(charge.type, charge.type.value)
        result = await payment_service.pay_charge(
            session, charge, amount, confirmed_by_id=user.id if user else None, today=date.today()
        )
        await session.commit()
    await state.clear()
    note = "закрыто полностью" if result["fully_paid"] else f"остаток {result['remaining']} ₽"
    await wiz_reply(message, f"✅ Оплата «{label}» {result['allocated']} ₽ отмечена ({note}).", reply_markup=main_menu_kb())


@router.callback_query(F.data.startswith("payfull:"))
async def payment_charge_full(callback: CallbackQuery, state: FSMContext) -> None:
    charge_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        charge = await session.get(Charge, charge_id)
    if charge is None:
        await callback.answer("Начисление не найдено", show_alert=True)
        return
    outstanding = charge.amount - charge.paid_amount
    await _finish_charge_payment(callback.message, callback.from_user.id, state, charge_id, outstanding)
    await callback.answer()


@router.message(PayFSM.amount)
async def payment_manual_save(message: Message, state: FSMContext) -> None:
    amount = _parse_amount(message.text)
    if amount is None or amount <= 0:
        await wiz_reply(message, "❌ Введите положительную сумму. Повторите:", reply_markup=cancel_kb())
        return
    data = await state.get_data()
    if data.get("pay_mode") == "charge":
        await _finish_charge_payment(message, message.from_user.id, state, data["charge_id"], amount)
        return
    async with async_session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        payment = await payment_service.register_payment(
            session, data["lease_id"], amount, payment_date=date.today()
        )
        await session.flush()
        # арендодатель отмечает вручную -> сразу подтверждаем и разносим по начислениям
        result = await payment_service.confirm_payment(
            session, payment, confirmed_by_id=user.id if user else None, today=date.today()
        )
        await session.commit()
    await state.clear()
    if result.get("fully_paid"):
        note = "начисления закрыты полностью"
    else:
        note = f"частично, остаток {result.get('remaining_debt')} ₽"
    await wiz_reply(message, f"✅ Оплата {amount} ₽ отмечена ({note}).", reply_markup=main_menu_kb())


# --- Отчёты ----------------------------------------------------------------
_MONTHS_RU = ["", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
              "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]


def _period_code(period: date) -> str:
    return f"{period.year:04d}{period.month:02d}"


def _period_from_code(code: str) -> date:
    return date(int(code[:4]), int(code[4:6]), 1)


def _period_ru(period: date) -> str:
    return f"{_MONTHS_RU[period.month]} {period.year}"


def _report_nav_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 По помещениям", callback_data=f"rep:prem:{code}"),
         InlineKeyboardButton(text="⚡ Электричество", callback_data=f"rep:elec:{code}")],
        [InlineKeyboardButton(text="🔴 Должники", callback_data=f"rep:debt:{code}"),
         InlineKeyboardButton(text="📅 Другой месяц", callback_data="rep:years")],
        [InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance")],
    ])


def _report_back_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ К сводке", callback_data=f"rep:main:{code}")],
        [InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance")],
    ])


@router.callback_query(F.data == "menu:reports")
async def reports(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_report_main(callback, _period_code(date.today()))


@router.callback_query(F.data.startswith("rep:main:"))
async def report_main(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _show_report_main(callback, callback.data.split(":")[2])


async def _show_report_main(callback: CallbackQuery, code: str) -> None:
    period = _period_from_code(code)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        if lid is None:
            await edit_or_send(callback.message, "Нет данных.", reply_markup=finance_back_kb())
            await callback.answer()
            return
        s = await report_service.monthly_summary(session, lid, period)
        notif_count = await task_service.count_task_notifications(session, lid)
    lines = [
        f"<b>📊 Сводка за {_period_ru(period)}</b>",
        f"💰 Доход (оплачено): {s['income']} ₽",
        f"   в том числе без арендатора: {s['standalone_income']} ₽",
        f"   не распределено по начислениям: {s['unallocated_income']} ₽",
        f"💸 Расход: {s['expense']} ₽",
        f"⚡ Электричество (начислено): {s['electricity']} ₽",
        f"🔴 Должников: {s['debtors']} из {s['leases']}" + (f" · долг {s['total_debt']} ₽" if s['total_debt'] > 0 else ""),
    ]
    await edit_or_send(callback.message, _notif_banner(notif_count) + "\n".join(lines), reply_markup=_report_nav_kb(code))
    await callback.answer()


@router.callback_query(F.data.startswith("rep:prem:"))
async def report_premises(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    code = callback.data.split(":")[2]
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        by_prem = await report_service.payments_by_premises(session, lid, _period_from_code(code)) if lid else []
    lines = [f"<b>🏠 Оплачено по помещениям — {_period_ru(_period_from_code(code))}</b>"]
    lines += [f"• {r['premises']}: {r['confirmed_total']} ₽" for r in by_prem] or ["— оплат за этот месяц нет"]
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=_report_back_kb(code))
    await callback.answer()


@router.callback_query(F.data.startswith("rep:elec:"))
async def report_electricity(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    code = callback.data.split(":")[2]
    period = _period_from_code(code)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        rows = await report_service.electricity_status(session, lid, period) if lid else []

    lines = [f"<b>⚡ Электричество — {_period_ru(period)}</b>"]
    if not rows:
        lines.append("— нет помещений со счётчиками")
    no_reading = [r["premises"] for r in rows if not r["has_reading"]]
    with_reading = [r for r in rows if r["has_reading"]]
    for r in with_reading:
        if r["charged"] <= 0:
            mark, tail = "•", "начисление не сформировано"
        elif r["is_paid"]:
            mark, tail = "✅", f"{r['charged']} ₽ — оплачено"
        else:
            mark, tail = "❌", f"{r['charged']} ₽ — долг {r['debt']} ₽"
        lines.append(f"{mark} {r['premises']}: {r['consumption']} кВт·ч · {tail}")
    if no_reading:
        lines.append("\n⏳ <b>Нет замера за месяц:</b> " + ", ".join(no_reading))
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=_report_back_kb(code))
    await callback.answer()


@router.callback_query(F.data.startswith("rep:debt:"))
async def report_debtors(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    code = callback.data.split(":")[2]
    period = _period_from_code(code)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        status = await report_service.tenant_payment_status(session, lid, period) if lid else {"rows": [], "total_debt": 0}
    debtors = [r for r in status["rows"] if r["debt"] > 0]
    lines = [f"<b>🔴 Должники — {_period_ru(period)}</b>"]
    if not debtors:
        lines.append("— нет должников 🎉")
    for r in debtors:
        phone = f" · 📞 {r['phone']}" if r.get("phone") else ""
        detail = f"\n   не оплачено: {r['unpaid_detail']}" if r.get("unpaid_detail") else ""
        lines.append(f"❌ {r['tenant']} · {r['premises']}: долг {r['debt']} ₽{phone}{detail}")
    if status["total_debt"] > 0:
        lines.append(f"\n<b>Итого долг: {status['total_debt']} ₽</b>")
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=_report_back_kb(code))
    await callback.answer()


@router.callback_query(F.data == "rep:years")
async def report_pick_year(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    cur = date.today().year
    years = [cur - 2, cur - 1, cur, cur + 1]
    rows = [[InlineKeyboardButton(text=str(y), callback_data=f"rep:months:{y}") for y in years]]
    rows.append([InlineKeyboardButton(text="◀️ К сводке", callback_data=f"rep:main:{_period_code(date.today())}")])
    await edit_or_send(callback.message, "Выберите год:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("rep:months:"))
async def report_pick_month(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    year = int(callback.data.split(":")[2])
    buttons = [InlineKeyboardButton(text=_MONTHS_RU[m][:3], callback_data=f"rep:main:{year:04d}{m:02d}") for m in range(1, 13)]
    rows = [buttons[i:i + 4] for i in range(0, 12, 4)]
    rows.append([InlineKeyboardButton(text="◀️ Год", callback_data="rep:years")])
    await edit_or_send(callback.message, f"Выберите месяц {year}:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


# --- Карта базы ---------------------------------------------------------------
# Если задан PUBLIC_BASE_URL — панель с кнопкой «🗺 Открыть карту» (страница
# собирается из БД при каждом открытии и сразу открывается на любом телефоне).
# Иначе (или если ссылку отправить не удалось) — как раньше, HTML-файлом.
def _map_kb(url: str | None = None, *, private: bool = True) -> InlineKeyboardMarkup:
    rows = []
    if url:
        if private and url.startswith("https://"):
            rows.append([InlineKeyboardButton(text="🗺 Открыть карту", web_app=WebAppInfo(url=url))])
        else:
            rows.append([InlineKeyboardButton(text="🗺 Открыть карту", url=url)])
    rows += [
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="map:refresh")],
        [InlineKeyboardButton(text="◀️ Учёт и финансы", callback_data="menu:finance"),
         InlineKeyboardButton(text="◀️ В меню", callback_data="nav:home")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _build_map(tg_id: int) -> tuple[BufferedInputFile, str] | None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, tg_id)
        if lid is None:
            return None
        html, summary = await karta_service.render_html(session, lid)
    file = BufferedInputFile(html, filename=f"Karta-{summary['now']:%Y-%m-%d}.html")
    return file, karta_service.caption(summary)


async def _build_map_link(tg_id: int) -> tuple[str, str] | None:
    """(ссылка, текст панели) или None — тогда карта отправляется файлом."""
    async with async_session_factory() as session:
        lid = await _landlord_id(session, tg_id)
        if lid is None:
            return None
        url = karta_link.map_url(lid)
        if url is None:
            return None
        data, not_on_plan = await karta_service.build_data(session, lid)
        unassigned = await karta_service.unassigned_count(session, lid)
    summary = karta_service.summarize(data, not_on_plan, now=datetime.now())
    summary["unassigned"] = unassigned
    return url, karta_service.caption(summary, link=True)


async def _send_map_link(message: Message, tg_id: int) -> bool:
    """Показывает панель со ссылкой на карту. False — нужно отправить файлом."""
    try:
        built = await _build_map_link(tg_id)
        if built is None:
            return False
        url, text = built
        private = getattr(getattr(message, "chat", None), "type", "private") == "private"
        await edit_or_send(message, text, reply_markup=_map_kb(url, private=private))
        return True
    except Exception as exc:  # неверный PUBLIC_BASE_URL и т.п. — не ломаемся, шлём файл
        logger.warning("Карта по ссылке не отправлена, отправляю файлом: %s", exc)
        return False


@router.callback_query(F.data == "menu:map")
async def base_map(callback: CallbackQuery, state: FSMContext) -> None:
    """Карта базы: ссылка (если настроена) или файл; файл становится панелью чата."""
    await state.clear()
    await callback.answer("Собираю карту…")
    if await _send_map_link(callback.message, callback.from_user.id):
        return
    await edit_or_send(callback.message, "⏳ Собираю карту базы…")
    built = await _build_map(callback.from_user.id)
    if built is None:
        await edit_or_send(callback.message, "Нет данных.", reply_markup=finance_back_kb())
        return
    file, cap = built
    doc = await callback.message.answer_document(file, caption=cap, reply_markup=_map_kb())
    _set_panel(doc)
    await _delete_safe(callback.message)


@router.callback_query(F.data == "map:refresh")
async def base_map_refresh(callback: CallbackQuery, state: FSMContext) -> None:
    """Пересобирает карту: новая ссылка/сводка или замена файла в том же сообщении."""
    await state.clear()
    if await _send_map_link(callback.message, callback.from_user.id):
        await callback.answer("Карта обновлена")
        return
    built = await _build_map(callback.from_user.id)
    if built is None:
        await callback.answer("Нет данных", show_alert=True)
        return
    file, cap = built
    try:
        await callback.message.edit_media(
            InputMediaDocument(media=file, caption=cap), reply_markup=_map_kb()
        )
        _set_panel(callback.message)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            doc = await callback.message.answer_document(file, caption=cap, reply_markup=_map_kb())
            _set_panel(doc)
            await _delete_safe(callback.message)
    await callback.answer("Карта обновлена")
