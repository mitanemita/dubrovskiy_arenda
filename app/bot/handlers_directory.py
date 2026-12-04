"""Справочники в боте: помещения, арендаторы, договоры, счётчики.

Мастера создания на инлайн-кнопках. Ожидание текстового сообщения (FSM)
используется только для непредсказуемого ввода: наименования, ИНН, номера,
суммы, даты. Всё остальное (тип арендатора, выбор арендатора/помещения,
пропуск необязательных полей, отмена) — кнопки. Навигация через callback
не перехватывается FSM-состояниями, поэтому переходы работают всегда.

Бизнес-логика и валидация — в app.services.directory_service (покрыто тестами).
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from app.bot.handlers_admin import (
    _landlord_id,
    _notif_banner,
    _parse_amount,
    _parse_date,
    _tasks_notif_count,
    edit_or_send,
    wiz_reply,
)
from app.db.base import async_session_factory
from app.db.enums import LeaseStatus, OrgType
from app.db.models import Lease, Premises, PropertySite, Tenant
from app.bot.keyboards import back_kb, cancel_kb, main_menu_kb
from app.services import directory_service

router = Router()

_ORG_TYPE_LABEL = {OrgType.ip: "ИП", OrgType.ooo: "ООО / юрлицо", OrgType.fiz: "Физлицо"}


# --- Хелперы ---------------------------------------------------------------
def _io_kb(skip_cb: str | None = None) -> InlineKeyboardMarkup:
    """Клавиатура под запросом ввода: необязательный «Пропустить» + «Отмена»."""
    rows: list[list[InlineKeyboardButton]] = []
    if skip_cb:
        rows.append([InlineKeyboardButton(text="⏭ Пропустить", callback_data=skip_cb)])
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _dir_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏢 Помещения", callback_data="dir:premises"),
         InlineKeyboardButton(text="👤 Арендаторы", callback_data="dir:tenants")],
        [InlineKeyboardButton(text="📄 Договоры", callback_data="dir:leases"),
         InlineKeyboardButton(text="🔌 Счётчики", callback_data="dir:meters")],
        [InlineKeyboardButton(text="🏦 Реквизиты арендодателя", callback_data="dir:landlord")],
        [InlineKeyboardButton(text="◀️ В меню", callback_data="nav:home")],
    ])


def _list_kb(add_cb: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить", callback_data=add_cb)],
        [InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")],
    ])


_PICK_PAGE = 10


def _short(value, limit: int = 100) -> str:
    text = str(value).replace("\n", " ").strip()
    return escape(text[:limit - 1] + "…" if len(text) > limit else text)


def _picker(items, offset: int, *, title: str, label, select_cb, page_cb,
            actions: list[list[InlineKeyboardButton]]) -> tuple[str, InlineKeyboardMarkup, int]:
    """Короткий список с номерами и стабильной постраничной навигацией."""
    total = len(items)
    offset = max(0, min(offset, ((total - 1) // _PICK_PAGE) * _PICK_PAGE if total else 0))
    page = items[offset:offset + _PICK_PAGE]
    lines = [title]
    if page:
        lines.append(f"Стр. {offset // _PICK_PAGE + 1}/{(total + _PICK_PAGE - 1) // _PICK_PAGE}. Нажмите №:")
        for n, item in enumerate(page, offset + 1):
            lines.append(f"{n}. {_short(label(item))}")
    else:
        lines.append("— пусто")
    buttons = [InlineKeyboardButton(text=str(n), callback_data=select_cb(item))
               for n, item in enumerate(page, offset + 1)]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    nav = []
    if offset:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=page_cb(offset - _PICK_PAGE)))
    if offset + _PICK_PAGE < total:
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=page_cb(offset + _PICK_PAGE)))
    if nav:
        rows.append(nav)
    rows.extend(actions)
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows), offset


# --- FSM -------------------------------------------------------------------
class PremisesFSM(StatesGroup):
    label = State()
    litera = State()
    address = State()
    area = State()


class EditFSM(StatesGroup):
    """Универсальный ввод нового значения при редактировании (kind/id/field — в state)."""
    value = State()


class TenantFSM(StatesGroup):
    name = State()
    org_type = State()
    inn = State()
    kpp = State()
    address = State()
    email = State()
    phone = State()


class LandlordFSM(StatesGroup):
    value = State()


class LeaseFSM(StatesGroup):
    tenant = State()
    premises = State()
    litera = State()
    contract_no = State()
    contract_date = State()
    rent = State()
    payment_day = State()


class MeterFSM(StatesGroup):
    premises = State()
    serial = State()
    label = State()
    coefficient = State()


# --- Меню справочников -----------------------------------------------------
@router.callback_query(F.data == "menu:directory")
async def directory_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    banner = _notif_banner(await _tasks_notif_count(callback.from_user.id))
    await edit_or_send(callback.message, banner + "🗂 Справочники — что открыть?", reply_markup=_dir_menu_kb())
    await callback.answer()


# --- Помещения -------------------------------------------------------------
_PREM_PAGE = 10
_PREM_TITLES = {"free": "🟢 Свободные", "occ": "🔴 Занятые", "all": "📋 Все"}


def _status_label(is_occupied: bool) -> str:
    return "🔴 занято" if is_occupied else "🟢 свободно"


def _all_premises_status(p: Premises, has_active_lease: bool) -> str:
    """Статус в общем списке: подтверждённый договор и готовность помещения."""
    if has_active_lease:
        return "🔵 арендовано"
    if p.is_occupied:
        return "⚪ занятость не подтверждена"
    return {
        None: "🟢 свободно",
        "ready": "🟢 свободно",
        "notready": "🟠 не готово",
        "closed": "⚫ не сдаётся",
        "tech": "⚙️ техническое",
        "build": "🔴 стройка",
    }.get(p.readiness, "⚪ нет данных")


async def _premises_picker_details(session, landlord_id: int):
    sites = (await session.execute(select(PropertySite.id, PropertySite.name).where(
        PropertySite.landlord_id == landlord_id
    ))).all()
    occupants = await directory_service.active_occupants(session, landlord_id)
    return dict(sites), occupants


def _premises_picker_label(p: Premises, sites: dict, occupants: dict, *, status: bool = True) -> str:
    site = sites.get(p.site_id, "площадка не указана")
    result = f"{directory_service.premises_title(p)[:45]} · {site[:25]}"
    if status:
        result += f" · {_all_premises_status(p, bool(occupants.get(p.id)))}"
    return result


def _prem_submenu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🟢 Свободные", callback_data="premlist:free:0"),
         InlineKeyboardButton(text="🔴 Занятые", callback_data="premlist:occ:0")],
        [InlineKeyboardButton(text="📋 Все", callback_data="premlist:all:0")],
        [InlineKeyboardButton(text="➕ Добавить", callback_data="dadd:premises")],
        [InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")],
    ])


async def _clear_keep_premises_navigation(state: FSMContext) -> None:
    """Сбросить ввод, сохранив возврат в открытый список помещений."""
    navigation = (await state.get_data()).get("premises_navigation")
    await state.clear()
    if navigation:
        await state.update_data(premises_navigation=navigation)


@router.callback_query(F.data == "dir:premises")
async def premises_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await edit_or_send(callback.message, "<b>🏢 Помещения</b> — что показать?", reply_markup=_prem_submenu_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("premlist:"))
async def premises_list(callback: CallbackQuery, state: FSMContext) -> None:
    """Постраничный список помещений с фильтром (все/свободные/занятые) и занятостью."""
    await state.clear()
    _, flt, raw_off = callback.data.split(":")
    offset = int(raw_off)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        items = await directory_service.list_premises(session, lid) if lid else []
        occ = await directory_service.active_occupants(session, lid) if lid else {}

    if flt == "free":
        items = [p for p in items if not p.is_occupied and not occ.get(p.id)]
    elif flt == "occ":
        items = [p for p in items if p.is_occupied or occ.get(p.id)]

    total = len(items)
    offset = max(0, min(offset, (total - 1) // _PREM_PAGE * _PREM_PAGE if total else 0))
    await state.update_data(premises_navigation={"filter": flt, "offset": offset})
    page = items[offset:offset + _PREM_PAGE]

    lines = [f"<b>🏢 Помещения — {_PREM_TITLES.get(flt, '')}</b>"]
    if not items:
        lines.append("— пусто")
    else:
        pages_total = (total + _PREM_PAGE - 1) // _PREM_PAGE
        lines.append(f"Стр. {offset // _PREM_PAGE + 1}/{pages_total}. Нажмите № для карточки:")
        for idx, p in enumerate(page, start=offset + 1):
            area = f", {'≈ ' if p.area_estimated else ''}{p.area} м²" if p.area is not None else ""
            who = ""
            if occ.get(p.id):
                who = " · " + _short(", ".join(occ[p.id]))
            status = _all_premises_status(p, bool(occ.get(p.id)))
            lines.append(f"{idx}. {_short(directory_service.premises_title(p))}{area} · {status}{who}")

    num_buttons = [
        InlineKeyboardButton(text=str(offset + idx), callback_data=f"ppick:{p.id}")
        for idx, p in enumerate(page, start=1)
    ]
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    nav = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"premlist:{flt}:{offset - _PREM_PAGE}"))
    if offset + _PREM_PAGE < total:
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"premlist:{flt}:{offset + _PREM_PAGE}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="◀️ Назад", callback_data="dir:premises")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def _render_premises_card(message, pid: int, state: FSMContext | None = None) -> bool:
    """Карточка помещения: занятость (авто), правка полей, удаление."""
    async with async_session_factory() as session:
        p = await session.get(Premises, pid)
        occ = await directory_service.active_occupants(session, p.landlord_id) if p else {}
        site = await session.get(PropertySite, p.site_id) if p and p.site_id else None
        active_leases = (await session.execute(select(Lease).where(
            Lease.premises_id == pid, Lease.status == LeaseStatus.active
        ))).scalars().all() if p else []
    if p is None:
        return False
    area = f", {'≈ ' if p.area_estimated else ''}{p.area} м²" if p.area is not None else ""
    text = (
        f"<b>Помещение</b>\n{escape(p.label)}{area}\n"
        f"Литера: {escape(p.litera or '— не указана')}\n"
        f"Площадка: {escape(site.name) if site else '— не указана'}\n"
        f"Готовность: {directory_service.READINESS_LABELS.get(p.readiness, 'не указана')}\n"
        f"Предполагаемая ставка: {p.asking_rate if p.asking_rate is not None else 'не указана'}"
        f"{' ₽/м²' if p.asking_rate is not None else ''}\n"
        f"Статус: {_status_label(bool(active_leases) or p.is_occupied)}"
    )
    if active_leases:
        text += "\nАрендатор: " + escape(", ".join(occ.get(p.id, [])))
        rent = sum((lease.rent_amount for lease in active_leases), Decimal(0))
        text += f"\nФактическая рента: {rent} ₽/мес"
        if p.area and len(active_leases) == 1:
            text += f"\nФактическая ставка: {'≈ ' if p.area_estimated else ''}{(rent / p.area).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} ₽/м²"
        else:
            text += "\nФактическая ставка: не рассчитана"
    navigation = (await state.get_data()).get("premises_navigation") if state else None
    back = (f"premlist:{navigation['filter']}:{navigation['offset']}"
            if navigation and navigation.get("filter") in _PREM_TITLES else "dir:premises")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить", callback_data=f"pedit:{p.id}"),
         InlineKeyboardButton(text="🗑 Удалить", callback_data=f"pdel:{p.id}")],
        [InlineKeyboardButton(text="🗺 Площадка", callback_data=f"psite:{p.id}"),
         InlineKeyboardButton(text="🏷 Готовность", callback_data=f"pread:{p.id}")],
        [InlineKeyboardButton(text="◀️ К помещениям", callback_data=back)],
    ])
    await wiz_reply(message, text, reply_markup=kb)
    return True


@router.callback_query(F.data.startswith("ppick:"))
async def premises_card(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    pid = int(callback.data.split(":", 1)[1])
    if not await _render_premises_card(callback.message, pid, state):
        await callback.answer("Помещение не найдено", show_alert=True)
        return
    await callback.answer()


@router.callback_query(F.data.startswith("pread:"))
async def premises_readiness_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    pid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        p = await session.get(Premises, pid)
        if p is None or p.landlord_id != lid:
            await callback.answer("Помещение не найдено", show_alert=True)
            return
    labels = directory_service.READINESS_LABELS
    colors = {"ready": "🟢", "notready": "🟠", "closed": "⚫", "tech": "⚙️", "build": "🔴"}
    buttons = [InlineKeyboardButton(text=f"{colors[code]} {label}", callback_data=f"prset:{pid}:{code}")
               for code, label in labels.items()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows += [[InlineKeyboardButton(text="⚪ Не указана", callback_data=f"prset:{pid}:none")],
             [InlineKeyboardButton(text="◀️ К помещению", callback_data=f"ppick:{pid}")]]
    await edit_or_send(callback.message, "Выберите готовность / тип помещения:",
                       reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("prset:"))
async def premises_set_readiness(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    _, raw_pid, code = callback.data.split(":")
    pid = int(raw_pid)
    if code != "none" and code not in directory_service.READINESS_LABELS:
        await callback.answer("Неизвестное значение", show_alert=True)
        return
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        p = await session.get(Premises, pid)
        if p is None or p.landlord_id != lid:
            await callback.answer("Помещение не найдено", show_alert=True)
            return
        p.readiness = None if code == "none" else code
        await session.commit()
    await _render_premises_card(callback.message, pid, state)
    await callback.answer("Готовность сохранена")


@router.callback_query(F.data.startswith("psite:"))
async def premises_site_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    parts = callback.data.split(":")
    pid = int(parts[1])
    offset = int(parts[2]) if len(parts) > 2 else 0
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        p = await session.get(Premises, pid)
        if not p or p.landlord_id != lid:
            await callback.answer("Помещение не найдено", show_alert=True)
            return
        sites = (await session.execute(select(PropertySite).where(
            PropertySite.landlord_id == lid
        ).order_by(PropertySite.name))).scalars().all()
    choices = [("Краснодар", "kr")] + [(site.name, str(site.id))
               for site in sites if site.name.casefold() != "краснодар"]
    text, kb, _ = _picker(choices, offset, title="Выберите площадку помещения:",
        label=lambda item: item[0], select_cb=lambda item: f"pset:{pid}:{item[1]}",
        page_cb=lambda page: f"psite:{pid}:{page}", actions=[
            [InlineKeyboardButton(text="➕ Другая площадка", callback_data=f"pfield:site:{pid}")],
            [InlineKeyboardButton(text="✖️ Убрать привязку", callback_data=f"pset:{pid}:none")],
            [InlineKeyboardButton(text="◀️ К помещению", callback_data=f"ppick:{pid}")],
        ])
    await edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("pset:"))
async def premises_set_site(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    _, raw_pid, raw_site = callback.data.split(":")
    pid = int(raw_pid)
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        p = await session.get(Premises, pid)
        if not p or p.landlord_id != lid:
            await callback.answer("Помещение не найдено", show_alert=True)
            return
        if raw_site == "kr":
            await directory_service.update_premises_field(session, pid, "site", "Краснодар")
        elif raw_site == "none":
            p.site_id = None
        else:
            site = await session.get(PropertySite, int(raw_site))
            if site is None or site.landlord_id != lid:
                await callback.answer("Площадка не найдена", show_alert=True)
                return
            p.site_id = site.id
        await session.commit()
    await _render_premises_card(callback.message, pid, state)
    await callback.answer("Площадка сохранена")


@router.callback_query(F.data.startswith("pedit:"))
async def premises_edit_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    pid = int(callback.data.split(":", 1)[1])
    buttons = [InlineKeyboardButton(text=title, callback_data=f"pfield:{field}:{pid}")
               for field, title in directory_service.PREMISES_FIELDS.items()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(text="◀️ Назад", callback_data=f"ppick:{pid}")])
    await edit_or_send(callback.message, "Что изменить?", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("pfield:"))
async def premises_edit_field(callback: CallbackQuery, state: FSMContext) -> None:
    _, field, pid = callback.data.split(":")
    await state.update_data(edit_kind="premises", edit_id=int(pid), edit_field=field)
    await state.set_state(EditFSM.value)
    hint = ("\nДля карты Краснодара укажите <b>Краснодар</b>. Для других площадок "
            "введите их название; пока у них нет планов." if field == "site" else "")
    await edit_or_send(
        callback.message,
        f"Введите новое значение — {directory_service.PREMISES_FIELDS[field]} (или «-» чтобы очистить):{hint}",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pdel:"))
async def premises_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await _clear_keep_premises_navigation(state)
    pid = int(callback.data.split(":", 1)[1])
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"pdelok:{pid}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data=f"ppick:{pid}")],
    ])
    await edit_or_send(callback.message, "Удалить помещение?", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("pdelok:"))
async def premises_delete(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    pid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        try:
            ok = await directory_service.delete_premises(session, pid)
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await edit_or_send(callback.message, f"❌ {exc}", reply_markup=_prem_submenu_kb())
            await callback.answer()
            return
    await edit_or_send(callback.message, "🗑 Помещение удалено." if ok else "Не найдено.", reply_markup=_prem_submenu_kb())
    await callback.answer()


@router.callback_query(F.data == "dadd:premises")
async def premises_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(PremisesFSM.label)
    await edit_or_send(callback.message, "Название/№ помещения:", reply_markup=_io_kb())
    await callback.answer()


@router.message(PremisesFSM.label)
async def premises_label(message: Message, state: FSMContext) -> None:
    if not message.text.strip():
        await wiz_reply(message, "❌ Название не может быть пустым. Повторите:", reply_markup=_io_kb())
        return
    await state.update_data(label=message.text.strip())
    await state.set_state(PremisesFSM.litera)
    await wiz_reply(message, _LITERA_PROMPT + "\n\nМожно пропустить — литера всё равно будет спрошена при добавлении арендатора.",
                    reply_markup=_io_kb("dsk:prem_lit"))


_LITERA_PROMPT = (
    "Литера помещения на территории базы (например <code>К1</code>, <code>Д</code>, <code>Е6</code>).\n"
    "Пишется как есть — у другой базы могут быть свои литеры."
)


async def _premises_ask_address(message: Message, state: FSMContext, *, edit: bool) -> None:
    await state.set_state(PremisesFSM.address)
    show = edit_or_send if edit else wiz_reply
    await show(message, "Адрес помещения (или пропустите):", reply_markup=_io_kb("dsk:prem_addr"))


@router.callback_query(PremisesFSM.litera, F.data == "dsk:prem_lit")
async def premises_skip_litera(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(litera=None)
    await _premises_ask_address(callback.message, state, edit=True)
    await callback.answer()


@router.message(PremisesFSM.litera)
async def premises_litera(message: Message, state: FSMContext) -> None:
    try:
        litera = directory_service.normalize_litera(message.text, required=True)
    except ValueError as exc:
        await wiz_reply(message, f"❌ {exc} Повторите или пропустите:", reply_markup=_io_kb("dsk:prem_lit"))
        return
    await state.update_data(litera=litera)
    await _premises_ask_address(message, state, edit=False)


@router.callback_query(PremisesFSM.address, F.data == "dsk:prem_addr")
async def premises_skip_addr(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(address=None)
    await state.set_state(PremisesFSM.area)
    await edit_or_send(callback.message, "Площадь, м² (или пропустите):", reply_markup=_io_kb("dsk:prem_area"))
    await callback.answer()


@router.message(PremisesFSM.address)
async def premises_address(message: Message, state: FSMContext) -> None:
    await state.update_data(address=message.text.strip())
    await state.set_state(PremisesFSM.area)
    await wiz_reply(message, "Площадь, м² (или пропустите):", reply_markup=_io_kb("dsk:prem_area"))


@router.callback_query(PremisesFSM.area, F.data == "dsk:prem_area")
async def premises_skip_area(callback: CallbackQuery, state: FSMContext) -> None:
    await _premises_finish(callback.message, callback.from_user.id, state, area=None)
    await callback.answer()


@router.message(PremisesFSM.area)
async def premises_area(message: Message, state: FSMContext) -> None:
    area = _parse_amount(message.text)
    if area is None or area <= 0:
        await wiz_reply(message, "❌ Введите положительное число или пропустите:", reply_markup=_io_kb("dsk:prem_area"))
        return
    await _premises_finish(message, message.from_user.id, state, area=area)


async def _premises_finish(message: Message, tg_id: int, state: FSMContext, *, area) -> None:
    """Создаёт помещение (по умолчанию свободно — занятость появится при привязке договора)."""
    data = await state.get_data()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, tg_id)
        try:
            p = await directory_service.create_premises(
                session, landlord_id=lid, label=data["label"], address=data.get("address"),
                area=area, is_occupied=False, litera=data.get("litera"),
            )
            await session.flush()
            label = directory_service.premises_title(p)
            pid = p.id
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await state.clear()
            await wiz_reply(message, f"❌ {exc}", reply_markup=main_menu_kb())
            return
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗺 Указать площадку", callback_data=f"psite:{pid}")],
        [InlineKeyboardButton(text="➕ Добавить помещение", callback_data="dadd:premises")],
        [InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")],
    ])
    await wiz_reply(message, f"✅ Помещение «{label}» добавлено (🟢 свободно).", reply_markup=kb)


# --- Арендаторы ------------------------------------------------------------
@router.callback_query(F.data == "dir:tenants")
@router.callback_query(F.data.startswith("dir:tenants:"))
async def tenants_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        items = await directory_service.list_tenants(session, lid) if lid else []
    offset = int(callback.data.rsplit(":", 1)[1]) if callback.data.startswith("dir:tenants:") else 0
    offset = max(0, min(offset // _PREM_PAGE * _PREM_PAGE, (len(items) - 1) // _PREM_PAGE * _PREM_PAGE if items else 0))
    page = items[offset:offset + _PREM_PAGE]
    lines = ["<b>👤 Арендаторы</b> (нажмите № для карточки):"]
    if not items:
        lines.append("— пусто")
    else:
        lines.append(f"Стр. {offset // _PREM_PAGE + 1}/{(len(items) + _PREM_PAGE - 1) // _PREM_PAGE}")
    for i, t in enumerate(page, start=offset + 1):
        lines.append(f"{i}. {_short(t.name)} · ИНН {_short(t.inn, 20)}")
    num_buttons = [InlineKeyboardButton(text=str(i), callback_data=f"tnpick:{t.id}") for i, t in enumerate(page, start=offset + 1)]
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    nav = []
    if offset:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"dir:tenants:{offset - _PREM_PAGE}"))
    if offset + _PREM_PAGE < len(items):
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"dir:tenants:{offset + _PREM_PAGE}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="➕ Добавить", callback_data="dadd:tenants")])
    rows.append([InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def _render_tenant_card(message, tid: int) -> bool:
    async with async_session_factory() as session:
        t = await session.get(Tenant, tid)
        peers = await directory_service.list_tenants(session, t.landlord_id) if t else []
    if t is None:
        return False
    offset = next((i // _PREM_PAGE * _PREM_PAGE for i, item in enumerate(peers) if item.id == tid), 0)
    lines = [
        f"<b>Арендатор</b>\n{escape(t.name)}",
        f"Тип: {_ORG_TYPE_LABEL.get(t.type, t.type.value)}",
        f"ИНН: {escape(t.inn)}" + (f" · КПП: {escape(t.kpp)}" if t.kpp else ""),
        f"Адрес: {escape(t.address or '—')}",
        f"Email: {escape(t.email or '—')} · Тел: {escape(t.phone or '—')}",
    ]
    buttons = [InlineKeyboardButton(text=title, callback_data=f"tnfield:{field}:{tid}")
               for field, title in directory_service.TENANT_FIELDS.items()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(text="🗑 Удалить арендатора", callback_data=f"tndel:{tid}")])
    rows.append([InlineKeyboardButton(text="◀️ К арендаторам", callback_data=f"dir:tenants:{offset}")])
    await wiz_reply(message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    return True


@router.callback_query(F.data.startswith("tnpick:"))
async def tenant_card(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    if not await _render_tenant_card(callback.message, tid):
        await callback.answer("Арендатор не найден", show_alert=True)
        return
    await callback.answer()


@router.callback_query(F.data.startswith("tnfield:"))
async def tenant_edit_field(callback: CallbackQuery, state: FSMContext) -> None:
    _, field, tid = callback.data.split(":")
    await state.update_data(edit_kind="tenant", edit_id=int(tid), edit_field=field)
    await state.set_state(EditFSM.value)
    await edit_or_send(
        callback.message,
        f"Введите новое значение — {directory_service.TENANT_FIELDS[field]} (или «-» чтобы очистить):",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("tndel:"))
async def tenant_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"tndelok:{tid}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data=f"tnpick:{tid}")],
    ])
    await edit_or_send(
        callback.message,
        "Удалить арендатора со всеми его договорами? Помещения освободятся.",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("tndelok:"))
async def tenant_delete(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    tid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        ok = await directory_service.delete_tenant(session, tid)
        await session.commit()
    await edit_or_send(callback.message, "🗑 Арендатор удалён." if ok else "Не найдено.", reply_markup=_list_kb("dadd:tenants"))
    await callback.answer()


@router.callback_query(F.data == "dadd:tenants")
async def tenant_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(TenantFSM.name)
    await edit_or_send(callback.message, "Наименование арендатора (как в документах):", reply_markup=_io_kb())
    await callback.answer()


@router.message(TenantFSM.name)
async def tenant_name(message: Message, state: FSMContext) -> None:
    if not message.text.strip():
        await wiz_reply(message, "❌ Наименование не может быть пустым. Повторите:", reply_markup=_io_kb())
        return
    await state.update_data(name=message.text.strip())
    await state.set_state(TenantFSM.org_type)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="ИП", callback_data="dt:ip"),
         InlineKeyboardButton(text="ООО", callback_data="dt:ooo"),
         InlineKeyboardButton(text="Физлицо", callback_data="dt:fiz")],
        [InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")],
    ])
    await wiz_reply(message, "Тип арендатора:", reply_markup=kb)


@router.callback_query(TenantFSM.org_type, F.data.startswith("dt:"))
async def tenant_type(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(org_type=callback.data.split(":", 1)[1])
    await state.set_state(TenantFSM.inn)
    await edit_or_send(callback.message, "ИНН (10 цифр для юрлица, 12 — для ИП/физлица):", reply_markup=_io_kb())
    await callback.answer()


@router.message(TenantFSM.inn)
async def tenant_inn(message: Message, state: FSMContext) -> None:
    inn = message.text.strip()
    if not inn.isdigit() or len(inn) not in (10, 12):
        await wiz_reply(message, "❌ ИНН — 10 или 12 цифр. Повторите:", reply_markup=_io_kb())
        return
    await state.update_data(inn=inn)
    await state.set_state(TenantFSM.kpp)
    await wiz_reply(message, 
        "КПП (9 цифр, обычно у ООО; для ИП/физлица — пропустите):",
        reply_markup=_io_kb("dsk:ten_kpp"),
    )


@router.callback_query(TenantFSM.kpp, F.data == "dsk:ten_kpp")
async def tenant_skip_kpp(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(kpp=None)
    await state.set_state(TenantFSM.address)
    await edit_or_send(callback.message, 
        "Адрес арендатора (нужен для УПД) или пропустите:", reply_markup=_io_kb("dsk:ten_addr")
    )
    await callback.answer()


@router.message(TenantFSM.kpp)
async def tenant_kpp(message: Message, state: FSMContext) -> None:
    kpp = message.text.strip()
    if not kpp.isdigit() or len(kpp) != 9:
        await wiz_reply(message, "❌ КПП — 9 цифр. Повторите или пропустите:", reply_markup=_io_kb("dsk:ten_kpp"))
        return
    await state.update_data(kpp=kpp)
    await state.set_state(TenantFSM.address)
    await wiz_reply(message, "Адрес арендатора (нужен для УПД) или пропустите:", reply_markup=_io_kb("dsk:ten_addr"))


@router.callback_query(TenantFSM.address, F.data == "dsk:ten_addr")
async def tenant_skip_addr(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(address=None)
    await state.set_state(TenantFSM.email)
    await edit_or_send(callback.message, 
        "Email арендатора (для отправки документов) или пропустите:", reply_markup=_io_kb("dsk:ten_email")
    )
    await callback.answer()


@router.message(TenantFSM.address)
async def tenant_address(message: Message, state: FSMContext) -> None:
    await state.update_data(address=message.text.strip())
    await state.set_state(TenantFSM.email)
    await wiz_reply(message, "Email арендатора (для отправки документов) или пропустите:", reply_markup=_io_kb("dsk:ten_email"))


@router.callback_query(TenantFSM.email, F.data == "dsk:ten_email")
async def tenant_skip_email(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(email=None)
    await state.set_state(TenantFSM.phone)
    await edit_or_send(callback.message, "Телефон арендатора или пропустите:", reply_markup=_io_kb("dsk:ten_phone"))
    await callback.answer()


@router.message(TenantFSM.email)
async def tenant_email(message: Message, state: FSMContext) -> None:
    await state.update_data(email=message.text.strip())
    await state.set_state(TenantFSM.phone)
    await wiz_reply(message, "Телефон арендатора или пропустите:", reply_markup=_io_kb("dsk:ten_phone"))


@router.callback_query(TenantFSM.phone, F.data == "dsk:ten_phone")
async def tenant_skip_phone(callback: CallbackQuery, state: FSMContext) -> None:
    await _tenant_finish(callback.message, callback.from_user.id, state, phone=None)
    await callback.answer()


@router.message(TenantFSM.phone)
async def tenant_phone(message: Message, state: FSMContext) -> None:
    await _tenant_finish(message, message.from_user.id, state, phone=message.text.strip())


async def _tenant_finish(message: Message, tg_id: int, state: FSMContext, *, phone: str | None) -> None:
    data = await state.get_data()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, tg_id)
        try:
            t = await directory_service.create_tenant(
                session,
                landlord_id=lid,
                name=data["name"],
                type=OrgType(data["org_type"]),
                inn=data["inn"],
                kpp=data.get("kpp"),
                address=data.get("address"),
                email=data.get("email"),
                phone=phone,
            )
            await session.flush()
            tid = t.id
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await state.clear()
            await wiz_reply(message, f"❌ {exc}", reply_markup=main_menu_kb())
            return
    await state.clear()
    await wiz_reply(message, f"✅ Арендатор #{tid} «{data['name']}» добавлен.", reply_markup=_list_kb("dadd:tenants"))


# --- Договоры --------------------------------------------------------------
@router.callback_query(F.data == "dir:leases")
@router.callback_query(F.data.startswith("dir:leases:"))
async def leases_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        items = await directory_service.list_leases(session, lid) if lid else []
        tmap = {t.id: t.name for t in (await directory_service.list_tenants(session, lid) if lid else [])}
        pmap = {p.id: directory_service.premises_title(p) for p in (await directory_service.list_premises(session, lid) if lid else [])}
    offset = int(callback.data.rsplit(":", 1)[1]) if callback.data.startswith("dir:leases:") else 0
    offset = max(0, min(offset // _PREM_PAGE * _PREM_PAGE, (len(items) - 1) // _PREM_PAGE * _PREM_PAGE if items else 0))
    page = items[offset:offset + _PREM_PAGE]
    lines = ["<b>📄 Договоры</b> (нажмите № для карточки):"]
    if not items:
        lines.append("— пусто")
    else:
        lines.append(f"Стр. {offset // _PREM_PAGE + 1}/{(len(items) + _PREM_PAGE - 1) // _PREM_PAGE}")
    for i, l in enumerate(page, start=offset + 1):
        lines.append(f"{i}. №{_short(l.contract_no, 40)} · {_short(tmap.get(l.tenant_id, '?'), 80)} · {_short(pmap.get(l.premises_id, '?'), 80)} · {l.rent_amount} ₽")
    num_buttons = [InlineKeyboardButton(text=str(i), callback_data=f"lpick:{l.id}") for i, l in enumerate(page, start=offset + 1)]
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    nav = []
    if offset:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"dir:leases:{offset - _PREM_PAGE}"))
    if offset + _PREM_PAGE < len(items):
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"dir:leases:{offset + _PREM_PAGE}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="➕ Добавить", callback_data="dadd:leases")])
    rows.append([InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def _render_lease_card(message, lease_id: int) -> bool:
    async with async_session_factory() as session:
        l = await session.get(Lease, lease_id)
        if l is None:
            return False
        tenant = await session.get(Tenant, l.tenant_id)
        premises = await session.get(Premises, l.premises_id)
        peers = await directory_service.list_leases(session, tenant.landlord_id) if tenant else []
    offset = next((i // _PREM_PAGE * _PREM_PAGE for i, item in enumerate(peers) if item.id == lease_id), 0)
    text = (
        f"<b>Договор №{_short(l.contract_no)}</b>\n"
        f"Арендатор: {_short(tenant.name if tenant else '?')}\n"
        f"Помещение: {_short(premises.label if premises else '?')}\n"
        f"Литера: {_short((premises.litera if premises else None) or '— не указана')}\n"
        f"Аренда: {l.rent_amount} ₽ · день оплаты: {l.payment_day}\n"
        f"Статус: {l.status.value}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Аренда ₽", callback_data=f"lrent:{lease_id}"),
         InlineKeyboardButton(text="📅 День оплаты", callback_data=f"lday:{lease_id}")],
        [InlineKeyboardButton(text="💵 Начисления (правка)", callback_data=f"lchg:{lease_id}")],
        [InlineKeyboardButton(text="🏠 Сменить помещение", callback_data=f"lprem:{lease_id}")],
        [InlineKeyboardButton(text="🗑 Удалить договор", callback_data=f"ldel:{lease_id}")],
        [InlineKeyboardButton(text="◀️ К договорам", callback_data=f"dir:leases:{offset}")],
    ])
    await wiz_reply(message, text, reply_markup=kb)
    return True


@router.callback_query(F.data.startswith("lpick:"))
async def lease_card(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if not await _render_lease_card(callback.message, int(callback.data.split(":", 1)[1])):
        await callback.answer("Договор не найден", show_alert=True)
        return
    await callback.answer()


@router.callback_query(F.data.startswith("lrent:"))
async def lease_edit_rent(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(edit_kind="lease_rent", edit_id=int(callback.data.split(":", 1)[1]))
    await state.set_state(EditFSM.value)
    await edit_or_send(callback.message, "Новая сумма аренды, ₽:", reply_markup=cancel_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("lday:"))
async def lease_edit_day(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(edit_kind="lease_day", edit_id=int(callback.data.split(":", 1)[1]))
    await state.set_state(EditFSM.value)
    await edit_or_send(callback.message, "Новый день оплаты (1..31):", reply_markup=cancel_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("lprem:"))
async def lease_reassign_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    parts = callback.data.split(":")
    lease_id = int(parts[1])
    offset = int(parts[2]) if len(parts) > 2 else 0
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        lease = await session.get(Lease, lease_id)
        tenant = await session.get(Tenant, lease.tenant_id) if lease else None
        if not tenant or tenant.landlord_id != lid:
            await callback.answer("Договор не найден", show_alert=True)
            return
        premises = await directory_service.list_premises(session, lid) if lid else []
        sites, occupants = await _premises_picker_details(session, lid) if lid else ({}, {})
    text, kb, _ = _picker(premises, offset, title="Выберите новое помещение:",
        label=lambda p: _premises_picker_label(p, sites, occupants),
        select_cb=lambda p: f"lpremok:{lease_id}:{p.id}", page_cb=lambda page: f"lprem:{lease_id}:{page}",
        actions=[[InlineKeyboardButton(text="◀️ Отмена", callback_data=f"lpick:{lease_id}")]])
    await edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("lpremok:"))
async def lease_reassign_apply(callback: CallbackQuery, state: FSMContext) -> None:
    _, lease_id, premises_id = callback.data.split(":")
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        lease = await session.get(Lease, int(lease_id))
        tenant = await session.get(Tenant, lease.tenant_id) if lease else None
        premises = await session.get(Premises, int(premises_id))
        if not tenant or tenant.landlord_id != lid or not premises or premises.landlord_id != lid:
            await callback.answer("Договор или помещение не найдено", show_alert=True)
            return
        await directory_service.update_lease(session, int(lease_id), premises_id=int(premises_id))
        await session.commit()
    await callback.answer("Помещение изменено")
    await _render_lease_card(callback.message, int(lease_id))


@router.callback_query(F.data.startswith("ldel:"))
async def lease_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    lease_id = int(callback.data.split(":", 1)[1])
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"ldelok:{lease_id}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data=f"lpick:{lease_id}")],
    ])
    await edit_or_send(callback.message, "Удалить договор со всеми начислениями и платежами? Помещение освободится.", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("ldelok:"))
async def lease_delete(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    lease_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        ok = await directory_service.delete_lease(session, lease_id)
        await session.commit()
    await edit_or_send(callback.message, "🗑 Договор удалён." if ok else "Не найдено.", reply_markup=_list_kb("dadd:leases"))
    await callback.answer()


# --- Универсальная правка значений (помещение/арендатор/договор) ------------
@router.message(EditFSM.value)
async def edit_value_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    kind = data.get("edit_kind")
    eid = data.get("edit_id")
    raw = message.text.strip()
    value = "" if raw == "-" else raw
    async with async_session_factory() as session:
        try:
            if kind == "premises":
                await directory_service.update_premises_field(session, eid, data["edit_field"], value)
                await session.commit()
                await _clear_keep_premises_navigation(state)
                await _render_premises_card(message, eid, state)
                return
            if kind == "tenant":
                await directory_service.update_tenant_field(session, eid, data["edit_field"], value)
                await session.commit()
                await state.clear()
                await _render_tenant_card(message, eid)
                return
            if kind == "lease_rent":
                amount = _parse_amount(raw)
                if amount is None or amount <= 0:
                    await wiz_reply(message, "❌ Введите положительную сумму. Повторите:", reply_markup=cancel_kb())
                    return
                await directory_service.update_lease(session, eid, rent_amount=amount)
                await session.commit()
                await state.clear()
                await _render_lease_card(message, eid)
                return
            if kind == "lease_day":
                if not raw.isdigit() or not 1 <= int(raw) <= 31:
                    await wiz_reply(message, "❌ День оплаты — число 1..31. Повторите:", reply_markup=cancel_kb())
                    return
                await directory_service.update_lease(session, eid, payment_day=int(raw))
                await session.commit()
                await state.clear()
                await _render_lease_card(message, eid)
                return
        except ValueError as exc:
            await session.rollback()
            await wiz_reply(message, f"❌ {exc}\nПовторите ввод:", reply_markup=cancel_kb())
            return
    await state.clear()
    await wiz_reply(message, "Готово.", reply_markup=main_menu_kb())


@router.callback_query(F.data == "dadd:leases")
async def lease_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _lease_tenant_page(callback, state, 0)


async def _lease_tenant_page(callback: CallbackQuery, state: FSMContext, offset: int) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        tenants = await directory_service.list_tenants(session, lid) if lid else []
    if not tenants:
        await edit_or_send(callback.message, 
            "Сначала добавьте арендатора (раздел «Арендаторы»).", reply_markup=_dir_menu_kb()
        )
        await callback.answer()
        return
    await state.set_state(LeaseFSM.tenant)
    text, kb, actual = _picker(tenants, offset, title="Выберите арендатора:",
        label=lambda t: f"{t.name} (ИНН {t.inn})", select_cb=lambda t: f"dlt:{t.id}",
        page_cb=lambda page: f"dltpage:{page}",
        actions=[[InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")]])
    await state.update_data(lease_tenant_page=actual)
    await edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(LeaseFSM.tenant, F.data.startswith("dltpage:"))
async def lease_tenant_page(callback: CallbackQuery, state: FSMContext) -> None:
    await _lease_tenant_page(callback, state, int(callback.data.split(":", 1)[1]))


@router.callback_query(LeaseFSM.tenant, F.data.startswith("dlt:"))
async def lease_pick_tenant(callback: CallbackQuery, state: FSMContext) -> None:
    tenant_id = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        tenant = await session.get(Tenant, tenant_id)
        if not tenant or tenant.landlord_id != lid:
            await callback.answer("Арендатор не найден", show_alert=True)
            return
    await state.update_data(tenant_id=tenant_id)
    await _lease_premises_page(callback, state, 0)


async def _lease_premises_page(callback: CallbackQuery, state: FSMContext, offset: int) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        premises = await directory_service.list_premises(session, lid) if lid else []
        sites, occupants = await _premises_picker_details(session, lid) if lid else ({}, {})
    if not premises:
        await state.clear()
        await edit_or_send(callback.message, 
            "Сначала добавьте помещение (раздел «Помещения»).", reply_markup=_dir_menu_kb()
        )
        await callback.answer()
        return
    await state.set_state(LeaseFSM.premises)
    text, kb, _ = _picker(premises, offset, title="Выберите помещение:",
        label=lambda p: _premises_picker_label(p, sites, occupants), select_cb=lambda p: f"dlp:{p.id}",
        page_cb=lambda page: f"dlppage:{page}", actions=[
            [InlineKeyboardButton(text="◀️ К арендаторам", callback_data="dlback:tenant")],
            [InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")],
        ])
    await edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(LeaseFSM.premises, F.data.startswith("dlppage:"))
async def lease_premises_page(callback: CallbackQuery, state: FSMContext) -> None:
    await _lease_premises_page(callback, state, int(callback.data.split(":", 1)[1]))


@router.callback_query(LeaseFSM.premises, F.data == "dlback:tenant")
async def lease_back_to_tenants(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await _lease_tenant_page(callback, state, data.get("lease_tenant_page", 0))


@router.callback_query(LeaseFSM.premises, F.data.startswith("dlp:"))
async def lease_pick_premises(callback: CallbackQuery, state: FSMContext) -> None:
    """После выбора помещения обязательно спрашиваем литеру (свободный текст)."""
    pid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        p = await session.get(Premises, pid)
    if p is None or p.landlord_id != lid:
        await callback.answer("Помещение не найдено", show_alert=True)
        return
    await state.update_data(premises_id=pid, premises_litera=p.litera)
    await state.set_state(LeaseFSM.litera)
    rows = []
    if p.litera:
        rows.append([InlineKeyboardButton(text=f"✅ Оставить литеру {p.litera}", callback_data="dll:keep")])
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")])
    current = f"Сейчас у помещения литера <b>{_short(p.litera)}</b> — оставьте её или введите другую." if p.litera \
        else "У помещения литера ещё не указана — введите её."
    await edit_or_send(
        callback.message,
        f"Помещение «{_short(p.label, 300)}».\n{_LITERA_PROMPT}\n\n{current}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


async def _lease_ask_contract_no(message: Message, state: FSMContext, litera: str, *, edit: bool) -> None:
    await state.update_data(litera=litera)
    await state.set_state(LeaseFSM.contract_no)
    show = edit_or_send if edit else wiz_reply
    await show(message, f"Литера: <b>{litera}</b>.\nНомер договора:", reply_markup=_io_kb())


@router.callback_query(LeaseFSM.litera, F.data == "dll:keep")
async def lease_keep_litera(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    litera = data.get("premises_litera")
    if not litera:
        await callback.answer("Введите литеру текстом", show_alert=True)
        return
    await _lease_ask_contract_no(callback.message, state, litera, edit=True)
    await callback.answer()


@router.message(LeaseFSM.litera)
async def lease_litera(message: Message, state: FSMContext) -> None:
    try:
        litera = directory_service.normalize_litera(message.text, required=True)
    except ValueError as exc:
        data = await state.get_data()
        rows = []
        if data.get("premises_litera"):
            rows.append([InlineKeyboardButton(text=f"✅ Оставить литеру {data['premises_litera']}", callback_data="dll:keep")])
        rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")])
        await wiz_reply(message, f"❌ {exc} Повторите:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        return
    await _lease_ask_contract_no(message, state, litera, edit=False)


@router.message(LeaseFSM.contract_no)
async def lease_contract_no(message: Message, state: FSMContext) -> None:
    if not message.text.strip():
        await wiz_reply(message, "❌ Номер договора не может быть пустым. Повторите:", reply_markup=_io_kb())
        return
    await state.update_data(contract_no=message.text.strip())
    await state.set_state(LeaseFSM.contract_date)
    await wiz_reply(message, "Дата договора ДД.ММ.ГГГГ:", reply_markup=_io_kb())


@router.message(LeaseFSM.contract_date)
async def lease_contract_date(message: Message, state: FSMContext) -> None:
    d = _parse_date(message.text)
    if d is None:
        await wiz_reply(message, "❌ Формат ДД.ММ.ГГГГ. Повторите:", reply_markup=_io_kb())
        return
    await state.update_data(contract_date=d.isoformat())
    await state.set_state(LeaseFSM.rent)
    await wiz_reply(message, "Сумма аренды в месяц, ₽:", reply_markup=_io_kb())


@router.message(LeaseFSM.rent)
async def lease_rent(message: Message, state: FSMContext) -> None:
    rent = _parse_amount(message.text)
    if rent is None or rent <= 0:
        await wiz_reply(message, "❌ Введите положительную сумму. Повторите:", reply_markup=_io_kb())
        return
    await state.update_data(rent=str(rent))
    await state.set_state(LeaseFSM.payment_day)
    await wiz_reply(message, 
        "День оплаты (1..31) или пропустите (по умолчанию 5):",
        reply_markup=_io_kb("dsk:lease_payday"),
    )


@router.callback_query(LeaseFSM.payment_day, F.data == "dsk:lease_payday")
async def lease_skip_payday(callback: CallbackQuery, state: FSMContext) -> None:
    await _lease_finish(callback.message, callback.from_user.id, state, payment_day=5)
    await callback.answer()


@router.message(LeaseFSM.payment_day)
async def lease_payment_day(message: Message, state: FSMContext) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 1 <= int(raw) <= 31:
        await wiz_reply(message, "❌ День оплаты — число 1..31. Повторите или пропустите:", reply_markup=_io_kb("dsk:lease_payday"))
        return
    await _lease_finish(message, message.from_user.id, state, payment_day=int(raw))


async def _lease_finish(message: Message, tg_id: int, state: FSMContext, *, payment_day: int) -> None:
    from datetime import date as _date

    from app.services import billing_service

    data = await state.get_data()
    async with async_session_factory() as session:
        try:
            lease = await directory_service.create_lease(
                session,
                tenant_id=data["tenant_id"],
                premises_id=data["premises_id"],
                contract_no=data["contract_no"],
                contract_date=_date.fromisoformat(data["contract_date"]),
                rent_amount=Decimal(data["rent"]),
                payment_day=payment_day,
                litera=data.get("litera"),
            )
            await session.flush()
            # Сразу начисляем аренду за текущий месяц, чтобы договор был виден в отчёте.
            await billing_service.create_rent_charge(session, lease, _date.today())
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await state.clear()
            await wiz_reply(message, f"❌ {exc}", reply_markup=main_menu_kb())
            return
    await state.clear()
    await wiz_reply(message, 
        f"✅ Договор №{data['contract_no']} создан · литера {data.get('litera') or '—'} "
        f"(день оплаты {payment_day}). Аренда за текущий месяц начислена.",
        reply_markup=_list_kb("dadd:leases"),
    )


# --- Счётчики --------------------------------------------------------------
@router.callback_query(F.data == "dir:meters")
@router.callback_query(F.data.startswith("dir:meters:"))
async def meters_list(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        items = await directory_service.list_meters(session, lid) if lid else []
    offset = int(callback.data.rsplit(":", 1)[1]) if callback.data.startswith("dir:meters:") else 0
    offset = max(0, min(offset // _PREM_PAGE * _PREM_PAGE, (len(items) - 1) // _PREM_PAGE * _PREM_PAGE if items else 0))
    page = items[offset:offset + _PREM_PAGE]
    lines = ["<b>🔌 Счётчики</b> (нажмите № для карточки):"]
    if not items:
        lines.append("— пусто")
    else:
        lines.append(f"Стр. {offset // _PREM_PAGE + 1}/{(len(items) + _PREM_PAGE - 1) // _PREM_PAGE}")
    num_buttons = []
    for i, (m, prem) in enumerate(page, start=offset + 1):
        title = m.serial_no or m.label or "счётчик"
        coeff = f" · k={m.coefficient}" if m.coefficient is not None else ""
        lines.append(f"{i}. {_short(prem)} · {_short(title)}{coeff}")
        num_buttons.append(InlineKeyboardButton(text=str(i), callback_data=f"mpick:{m.id}"))
    rows = [num_buttons[i:i + 5] for i in range(0, len(num_buttons), 5)]
    nav = []
    if offset:
        nav.append(InlineKeyboardButton(text="◀️ Пред.", callback_data=f"dir:meters:{offset - _PREM_PAGE}"))
    if offset + _PREM_PAGE < len(items):
        nav.append(InlineKeyboardButton(text="След. ▶️", callback_data=f"dir:meters:{offset + _PREM_PAGE}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="➕ Добавить", callback_data="dadd:meters")])
    rows.append([InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")])
    await edit_or_send(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("mpick:"))
async def meter_card(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    mid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        from app.db.models import Meter
        m = await session.get(Meter, mid)
        prem = await session.get(Premises, m.premises_id) if m else None
        peers = await directory_service.list_meters(session, prem.landlord_id) if prem else []
    if m is None:
        await callback.answer("Счётчик не найден", show_alert=True)
        return
    offset = next((i // _PREM_PAGE * _PREM_PAGE for i, (item, _) in enumerate(peers) if item.id == mid), 0)
    title = m.serial_no or m.label or "счётчик"
    coeff = m.coefficient if m.coefficient is not None else "по умолчанию"
    text = f"<b>Счётчик</b>\n{_short(title)}\nПомещение: {_short(prem.label if prem else '?')}\nКоэффициент: {coeff}"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Удалить счётчик", callback_data=f"mdel:{mid}")],
        [InlineKeyboardButton(text="◀️ К счётчикам", callback_data=f"dir:meters:{offset}")],
    ])
    await edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("mdel:"))
async def meter_delete_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    mid = int(callback.data.split(":", 1)[1])
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"mdelok:{mid}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data=f"mpick:{mid}")],
    ])
    await edit_or_send(callback.message, "Удалить счётчик со всеми его показаниями?", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("mdelok:"))
async def meter_delete(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    mid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        ok = await directory_service.delete_meter(session, mid)
        await session.commit()
    await edit_or_send(callback.message, "🗑 Счётчик удалён." if ok else "Не найдено.", reply_markup=_list_kb("dadd:meters"))
    await callback.answer()


@router.callback_query(F.data == "dadd:meters")
async def meter_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await _meter_premises_page(callback, state, 0)


async def _meter_premises_page(callback: CallbackQuery, state: FSMContext, offset: int) -> None:
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        premises = await directory_service.list_premises(session, lid) if lid else []
        sites, occupants = await _premises_picker_details(session, lid) if lid else ({}, {})
    if not premises:
        await edit_or_send(callback.message, 
            "Сначала добавьте помещение (раздел «Помещения»).", reply_markup=_dir_menu_kb()
        )
        await callback.answer()
        return
    await state.set_state(MeterFSM.premises)
    text, kb, _ = _picker(premises, offset, title="Помещение счётчика:",
        label=lambda p: _premises_picker_label(p, sites, occupants, status=False), select_cb=lambda p: f"dmp:{p.id}",
        page_cb=lambda page: f"dmppage:{page}",
        actions=[[InlineKeyboardButton(text="✖️ Отмена", callback_data="nav:home")]])
    await edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(MeterFSM.premises, F.data.startswith("dmppage:"))
async def meter_premises_page(callback: CallbackQuery, state: FSMContext) -> None:
    await _meter_premises_page(callback, state, int(callback.data.split(":", 1)[1]))


@router.callback_query(MeterFSM.premises, F.data.startswith("dmp:"))
async def meter_pick_premises(callback: CallbackQuery, state: FSMContext) -> None:
    pid = int(callback.data.split(":", 1)[1])
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        p = await session.get(Premises, pid)
        if not p or p.landlord_id != lid:
            await callback.answer("Помещение не найдено", show_alert=True)
            return
    await state.update_data(premises_id=pid)
    await state.set_state(MeterFSM.serial)
    await edit_or_send(callback.message, "Серийный номер счётчика или пропустите:", reply_markup=_io_kb("dsk:meter_serial"))
    await callback.answer()


@router.callback_query(MeterFSM.serial, F.data == "dsk:meter_serial")
async def meter_skip_serial(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(serial=None)
    await state.set_state(MeterFSM.label)
    await edit_or_send(callback.message, "Метка/название счётчика или пропустите:", reply_markup=_io_kb("dsk:meter_label"))
    await callback.answer()


@router.message(MeterFSM.serial)
async def meter_serial(message: Message, state: FSMContext) -> None:
    await state.update_data(serial=message.text.strip())
    await state.set_state(MeterFSM.label)
    await wiz_reply(message, "Метка/название счётчика или пропустите:", reply_markup=_io_kb("dsk:meter_label"))


@router.callback_query(MeterFSM.label, F.data == "dsk:meter_label")
async def meter_skip_label(callback: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(label=None)
    await state.set_state(MeterFSM.coefficient)
    await edit_or_send(callback.message, "Коэффициент (напр. 0.93) или пропустите:", reply_markup=_io_kb("dsk:meter_coeff"))
    await callback.answer()


@router.message(MeterFSM.label)
async def meter_label(message: Message, state: FSMContext) -> None:
    await state.update_data(label=message.text.strip())
    await state.set_state(MeterFSM.coefficient)
    await wiz_reply(message, "Коэффициент (напр. 0.93) или пропустите:", reply_markup=_io_kb("dsk:meter_coeff"))


@router.callback_query(MeterFSM.coefficient, F.data == "dsk:meter_coeff")
async def meter_skip_coeff(callback: CallbackQuery, state: FSMContext) -> None:
    await _meter_finish(callback.message, callback.from_user.id, state, coefficient=None)
    await callback.answer()


@router.message(MeterFSM.coefficient)
async def meter_coefficient(message: Message, state: FSMContext) -> None:
    coeff = _parse_amount(message.text)
    if coeff is None or coeff <= 0:
        await wiz_reply(message, "❌ Введите положительное число или пропустите:", reply_markup=_io_kb("dsk:meter_coeff"))
        return
    await _meter_finish(message, message.from_user.id, state, coefficient=coeff)


async def _meter_finish(message: Message, tg_id: int, state: FSMContext, *, coefficient: Decimal | None) -> None:
    data = await state.get_data()
    async with async_session_factory() as session:
        try:
            meter = await directory_service.create_meter(
                session,
                premises_id=data["premises_id"],
                serial_no=data.get("serial"),
                label=data.get("label"),
                coefficient=coefficient,
            )
            await session.flush()
            meter_id = meter.id
            await session.commit()
        except ValueError as exc:
            await session.rollback()
            await state.clear()
            await wiz_reply(message, f"❌ {exc}", reply_markup=main_menu_kb())
            return
    await state.clear()
    await wiz_reply(message, f"✅ Счётчик #{meter_id} добавлен.", reply_markup=_list_kb("dadd:meters"))


# --- Реквизиты арендодателя ------------------------------------------------
def _landlord_view(landlord) -> str:
    from app.services.directory_service import LANDLORD_FIELDS
    lines = ["<b>🏦 Реквизиты арендодателя</b>", "(нажмите поле, чтобы изменить)", ""]
    for field, title in LANDLORD_FIELDS.items():
        val = getattr(landlord, field, None) or "—"
        lines.append(f"{title}: {val}")
    return "\n".join(lines)


def _landlord_kb() -> InlineKeyboardMarkup:
    from app.services.directory_service import LANDLORD_FIELDS
    items = [InlineKeyboardButton(text=title, callback_data=f"dlf:{field}")
             for field, title in LANDLORD_FIELDS.items()]
    rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    rows.append([InlineKeyboardButton(text="◀️ Справочники", callback_data="menu:directory")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "dir:landlord")
async def landlord_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    async with async_session_factory() as session:
        lid = await _landlord_id(session, callback.from_user.id)
        landlord = await directory_service.get_landlord(session, lid) if lid else None
    if landlord is None:
        await edit_or_send(callback.message, "Арендодатель не найден.", reply_markup=back_kb())
        await callback.answer()
        return
    await edit_or_send(callback.message, _landlord_view(landlord), reply_markup=_landlord_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("dlf:"))
async def landlord_field_pick(callback: CallbackQuery, state: FSMContext) -> None:
    from app.services.directory_service import LANDLORD_FIELDS
    field = callback.data.split(":", 1)[1]
    if field not in LANDLORD_FIELDS:
        await callback.answer("Неизвестное поле", show_alert=True)
        return
    await state.update_data(landlord_field=field)
    await state.set_state(LandlordFSM.value)
    await edit_or_send(callback.message, f"Введите новое значение — {LANDLORD_FIELDS[field]}:", reply_markup=_io_kb())
    await callback.answer()


@router.message(LandlordFSM.value)
async def landlord_field_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    field = data["landlord_field"]
    async with async_session_factory() as session:
        lid = await _landlord_id(session, message.from_user.id)
        try:
            landlord = await directory_service.update_landlord_field(session, lid, field, message.text)
            await session.commit()
            await session.refresh(landlord)
            view = _landlord_view(landlord)
        except ValueError as exc:
            await session.rollback()
            await wiz_reply(message, f"❌ {exc}\nПовторите ввод:", reply_markup=_io_kb())
            return
    await state.clear()
    await wiz_reply(message, "✅ Сохранено.\n\n" + view, reply_markup=_landlord_kb())
