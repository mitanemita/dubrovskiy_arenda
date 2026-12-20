"""Формы ручного учёта."""
import re
from hashlib import sha256
from unicodedata import normalize
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiohttp import web
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db.enums import ExpenseCategory
from app.db.models import FinanceSubmission, Meter, Premises, StandaloneReceipt
from app.services import (
    billing_service,
    directory_service,
    expense_service,
    reading_service,
)
from app.web import context as ctx
from app.web.pages import alphabetical, e, page

EXPENSES = {
    ExpenseCategory.server: "Серверная", ExpenseCategory.electricity: "Электричество",
    ExpenseCategory.salary: "Зарплата", ExpenseCategory.travel: "Командировки",
    ExpenseCategory.repair: "Ремонт", ExpenseCategory.docs: "Документация",
    ExpenseCategory.taxes: "Налоги", ExpenseCategory.other: "Прочее",
}


def today():
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def expense_form(request, period):
    options = "".join(f'<option value="{category.value}">{label}</option>' for category, label in sorted(EXPENSES.items(), key=lambda item: alphabetical(item[1])))
    action = "/app/finance/expense"
    submission = request[ctx.new_submission](action)
    return f"""<form method="post" action="{action}">
<input type="hidden" name="submission" value="{submission}">
<div class="grid"><label>Категория<select name="category">{options}</select></label>
<label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<label>Сумма, ₽<input name="amount" inputmode="decimal" required></label></div>
<label>Комментарий<input name="description" maxlength="500"></label><button>Добавить расход</button></form>"""


def reading_form(request, period, meters):
    options = "".join(
        f'<option value="{meter.id}">{e(label)} · {e(meter.label or meter.serial_no or "Счётчик")}</option>'
        for meter, label in sorted(meters, key=lambda row: (alphabetical(row[1]), alphabetical(row[0].label or row[0].serial_no)))
    )
    if not options:
        return '<p>Добавьте счётчик, чтобы вносить показания.</p>'
    return f"""<form method="post" action="/app/finance/reading">
<input type="hidden" name="submission" value="{request[ctx.new_submission]('/app/finance/reading')}">
<div class="grid"><label>Счётчик<select name="meter">{options}</select></label>
<label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<label>Текущее показание, кВт·ч<input name="amount" inputmode="decimal" required></label></div>
<button>Сохранить показание</button></form>"""


def entry(data):
    raw = str(data.get("amount", "")).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", raw):
        raise ValueError("Введите число с точностью до двух знаков после запятой.")
    try:
        period = date.fromisoformat(str(data.get("month", "")) + "-01")
    except ValueError as exc:
        raise ValueError("Укажите корректный месяц.") from exc
    return period, Decimal(raw)


def form_error(text):
    return page("Проверьте данные", f'<h1>Проверьте данные</h1><p role="alert">{e(text)}</p><a href="/app/finance">К учёту</a>',
                signed_in=True, status=422)


REFERENCE_FIELD = '<label>ID банковской операции (необязательно)<input name="external_id" maxlength="128" autocomplete="off"></label>'


async def claim_submission(request, data, *, incoming=False):
    token = str(data.get("submission", ""))
    if not request[ctx.valid_submission](token):
        raise ValueError("Форма устарела. Откройте её заново.")
    db = request[ctx.db]
    ref = normalize("NFC", str(data.get("external_id", "")).strip()) if incoming else ""
    if len(ref) > 128 or (ref and not ref.isprintable()):
        raise ValueError("Проверьте идентификатор операции.")
    digest = sha256(ref.encode()).hexdigest() if ref else None
    statement = insert(FinanceSubmission).values(token=token, landlord_id=request[ctx.landlord], external_digest=digest)
    claimed = await db.scalar(statement.on_conflict_do_nothing().returning(FinanceSubmission.token))
    if claimed is None and ref:
        raise ValueError("Этот идентификатор уже учтён. Сверьте поступление.")
    if claimed is None:
        raise ValueError("Эта форма уже отправлена.")


async def save_expense(request):
    data = await request.post()
    try:
        period, amount = entry(data)
        description = str(data.get("description", "")).strip() or None
        if amount <= 0 or len(description or "") > 500:
            raise ValueError("Введите положительную сумму и комментарий до 500 символов.")
        if data.get("category") not in {category.value for category in EXPENSES}:
            raise ValueError("Выберите категорию расхода.")
        await claim_submission(request, data)
    except ValueError as exc:
        return form_error(str(exc))
    db = request[ctx.db]
    user_id = request[ctx.operator_id]
    await expense_service.add_expense(
        db, landlord_id=request[ctx.landlord], category=ExpenseCategory(data["category"]),
        amount=amount, period=period, description=description, created_by_id=user_id,
    )
    await db.commit()
    return web.HTTPSeeOther(f"/app/finance?month={period:%Y-%m}")


async def save_reading(request):
    data = await request.post()
    db = request[ctx.db]
    try:
        period, amount = entry(data)
        raw_meter = str(data.get("meter", ""))
        if not re.fullmatch(r"[0-9]{1,10}", raw_meter) or int(raw_meter) >= 2**31:
            raise ValueError("Выберите счётчик.")
        meter = await db.scalar(select(Meter).join(Premises).where(
            Meter.id == int(raw_meter), Premises.landlord_id == request[ctx.landlord]
        ).with_for_update(of=Meter))
        if meter is None:
            raise ValueError("Счётчик не найден.")
        user_id = request[ctx.operator_id]
        await claim_submission(request, data)
        await reading_service.upsert_reading(db, meter, period=period, curr_value=amount, created_by_id=user_id)
        await db.flush()
        next_period = await reading_service.next_reading_period(db, meter.id, period)
        for affected in (period, next_period):
            if affected is not None:
                await billing_service.sync_electricity_charges(db, meter.premises_id, affected, today())
    except ValueError as exc:
        await db.rollback()
        return form_error(str(exc))
    await db.commit()
    return web.HTTPSeeOther(f"/app/finance?month={period:%Y-%m}")


async def forms(request, period):
    meters = await directory_service.list_meters(request[ctx.db], request[ctx.landlord])
    return f"""<details class="panel"><summary>Добавить расход</summary>{expense_form(request, period)}</details>
<details class="panel"><summary>Внести показания</summary>{reading_form(request, period, meters)}</details>
<details class="panel"><summary>Поступление без договора</summary>{receipt_form(request, period)}</details>"""


def receipt_form(request, period):
    action = "/app/finance/receipt"
    submission = request[ctx.new_submission](action)
    return f"""<form method="post" action="{action}">
<input type="hidden" name="submission" value="{submission}">
<div class="grid"><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<label>Сумма, ₽<input name="amount" inputmode="decimal" required></label></div>
{REFERENCE_FIELD}<button>Записать поступление</button></form>"""


async def save_receipt(request):
    data = await request.post()
    try:
        period, amount = entry(data)
        if amount <= 0:
            raise ValueError("Введите положительную сумму.")
        await claim_submission(request, data, incoming=True)
    except ValueError as exc:
        return form_error(str(exc))
    db = request[ctx.db]
    db.add(StandaloneReceipt(
        landlord_id=request[ctx.landlord], period=period, amount=amount,
        payment_date=today(), created_by_id=request[ctx.operator_id],
    ))
    await db.commit()
    return web.HTTPSeeOther(f"/app/finance?month={period:%Y-%m}")
