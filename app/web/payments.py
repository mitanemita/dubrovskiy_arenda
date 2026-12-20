"""Приём оплат и корректировки с проверкой принадлежности записи."""
import re
from datetime import date
from decimal import Decimal

from aiohttp import web
from sqlalchemy import func, select

from app.db.enums import ChargeType, LeaseStatus
from app.db.models import Charge, Expense, Lease, Premises, Tenant
from app.services import adjustment_service, billing_service, lease_history, payment_service, terms
from app.web import context as ctx
from app.web.finance import EXPENSES, REFERENCE_FIELD, claim_submission, form_error, today
from app.web.pages import alphabetical, e, page

CHARGE_LABELS = {
    ChargeType.rent: "Аренда", ChargeType.electricity: "Электричество",
    ChargeType.penalty: "Пеня", ChargeType.other: "Прочее",
}


def amount(raw):
    value = str(raw or "").strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Укажите сумму с точностью до копеек.")
    return Decimal(value)


def selected_month(raw):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", str(raw)):
        raise ValueError("Укажите месяц.")
    return date.fromisoformat(str(raw) + "-01")


async def lease_for(request, *, lock=False):
    query = select(Lease, Tenant.name).join(Tenant).where(
        Lease.id == int(request.match_info["id"]), Tenant.landlord_id == request[ctx.landlord],
    )
    row = (await request[ctx.db].execute(query.with_for_update(of=Lease) if lock else query)).one_or_none()
    if row is None:
        raise web.HTTPNotFound()
    return row


async def charges_for(db, lease_id, period, *, lock=False):
    query = select(Charge).where(Charge.lease_id == lease_id, Charge.period == period).order_by(Charge.type, Charge.id)
    return list((await db.scalars(query.with_for_update() if lock else query)).all())


def can_pay(lease, period, day):
    start = lease.start_date or lease.contract_date
    return (lease.status == LeaseStatus.active and start <= day
            and billing_service.period_start(start) <= period
            and (not lease.end_date or lease.end_date >= max(period, day)))


def debt_total(charges, kind=None):
    return sum((max(c.amount - c.paid_amount, Decimal(0))
                for c in charges if kind is None or c.type == kind), Decimal(0))


async def estimate_period(db, lease, period, charges):
    rent = debt_total(charges, ChargeType.rent)
    balance = debt_total(charges)
    kinds = {item.type for item in charges}
    if ChargeType.rent not in kinds:
        rent = await terms.rent(db, await billing_service._landlord_id_for_lease(db, lease), lease, period)
        balance += rent
    if ChargeType.electricity not in kinds:
        balance += await billing_service.electricity_total(db, lease, period) or Decimal(0)
    return balance, rent


def month_summary(info):
    parts = [f"Срок оплаты {info.due:%d.%m.%Y}" if info.due else "Срок оплаты не указан"]
    if not info.charges:
        parts.append("Нет начислений")
    else:
        paid = sum(c.paid_amount for c in info.charges)
        parts.append(f"Оплачено {paid:,.2f} ₽".replace(",", " "))
        dates = sorted({day for rows in info.payments.values() for day, _ in rows if day})
        if dates:
            label = "Дата оплаты" if len(dates) == 1 else "Даты оплаты"
            parts.append(label + " " + ", ".join(f"{day:%d.%m.%Y}" for day in dates))
    return " · ".join(parts)


async def contract_index(request):
    db = request[ctx.db]
    try:
        period = selected_month(request.query.get("month", today().strftime("%Y-%m")))
    except ValueError as exc:
        return form_error(str(exc))
    leases = (await db.execute(select(Lease, Tenant.name, Premises.label).join(Tenant).join(Premises).where(
        Tenant.landlord_id == request[ctx.landlord],
    ))).all()
    leases.sort(key=lambda row: (alphabetical(row[1]), alphabetical(row[0].contract_no)))
    history = await lease_history.for_month(db, request[ctx.landlord], [row[0] for row in leases], period)
    items = []
    current_day = today()
    for lease, name, premises in leases:
        info = history[lease.id]
        if not info.charges and not lease_history.overlaps(lease, period):
            continue
        current = [item for item in info.charges if item.type == ChargeType.rent]
        outstanding = debt_total(current) if current else info.rent
        eligible = can_pay(lease, period, current_day)
        select_rent = ""
        if eligible and outstanding is not None and outstanding > 0:
            select_rent = (f'<input type="checkbox" name="rent" form="rent-selection" value="{lease.id}:{outstanding}" '
                           f'data-cents="{int(outstanding * 100)}" aria-label="Отметить аренду: {e(name)}, договор {e(lease.contract_no)}">')
        if not eligible:
            ended = lease.status == LeaseStatus.ended or (lease.end_date and lease.end_date < current_day)
            display = "Договор завершён" if ended else "Вне срока договора"
            if info.charges:
                display += f" · Остаток {debt_total(info.charges):,.2f} ₽".replace(",", " ")
        elif outstanding is None:
            display = "Сверьте ставку аренды"
        else:
            display = f"Остаток аренды {outstanding:,.2f} ₽".replace(",", " ") if outstanding else "Аренда закрыта"
        display += " · " + month_summary(info)
        path = f"/app/finance/contracts/{lease.id}?month={period:%Y-%m}"
        items.append(f"""<article class="list-item" data-search-item>
<span>{select_rent}</span><details id="lease-{lease.id}" data-payment-panel="{path}">
<summary>{e(name)} <span class="metadata">{e(premises)} · № {e(lease.contract_no)} · {display}</span></summary>
<div class="detail-body" data-panel-target><a href="{path}">Карточка договора</a></div>
</details></article>""")
    token = request[ctx.new_submission]("/app/finance/contracts/batch")
    return page("Оплаты", f"""<div class="section-head"><h1>Оплаты</h1>
<form method="get" class="month-picker" data-month-picker><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<button class="secondary">Показать</button></form></div>
<div class="stack" id="payment-workspace" data-inline-region><section class="panel">
<div class="toolbar"><label class="search">Поиск<input type="search" data-filter placeholder="Арендатор, помещение или договор"></label>
<form id="rent-selection" class="toolbar" method="post" action="/app/finance/contracts/batch" data-inline data-selection
data-confirm="Записать оплату аренды по выбранным договорам?">
<input type="hidden" name="month" value="{period:%Y-%m}"><input type="hidden" name="submission" value="{token}">
<button>Отметить аренду выбранных</button><output></output></form></div>
{''.join(items) or '<p>За выбранный месяц договоров нет.</p>'}</section></div>""", signed_in=True)


async def record_selected(request):
    form = await request.post()
    db = request[ctx.db]
    try:
        period = selected_month(form.get("month"))
        selected = form.getall("rent", [])
        if not 0 < len(selected) <= 100:
            raise ValueError("Выберите от одного до ста договоров.")
        balances = {}
        for entry in selected:
            raw_id, _, raw_amount = str(entry).partition(":")
            if not re.fullmatch(r"[0-9]{1,10}", raw_id) or not 0 < int(raw_id) < 2**31:
                raise ValueError("Проверьте выбранные договоры.")
            balances[int(raw_id)] = amount(raw_amount)
        await claim_submission(request, form)
        leases = (await db.scalars(select(Lease).join(Tenant).where(
            Lease.id.in_(balances), Tenant.landlord_id == request[ctx.landlord],
        ).order_by(Lease.id).with_for_update(of=Lease))).all()
        current_day = today()
        if len(leases) != len(balances) or any(not can_pay(lease, period, current_day) for lease in leases):
            raise ValueError("Один из договоров больше недоступен для оплаты.")
        for lease in leases:
            await record_period(db, lease, period, ChargeType.rent, balances[lease.id],
                                request[ctx.operator_id], current_day)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return form_error(str(exc))
    return web.HTTPSeeOther(f"/app/finance/contracts?month={period:%Y-%m}")


async def contract(request):
    lease, tenant = await lease_for(request)
    db = request[ctx.db]
    if "month" in request.query:
        try:
            period = selected_month(request.query["month"])
        except ValueError as exc:
            return form_error(str(exc))
    elif lease.status == LeaseStatus.ended or (lease.end_date and lease.end_date < today()):
        latest = await db.scalar(select(func.max(Charge.period)).where(Charge.lease_id == lease.id))
        period = latest or (lease.end_date or today()).replace(day=1)
    else:
        period = today().replace(day=1)
    info = (await lease_history.for_month(db, request[ctx.landlord], [lease], period))[lease.id]
    charges = info.charges
    action = f"/app/finance/contracts/{lease.id}"
    active = can_pay(lease, period, today())
    rows = ""
    for charge in charges:
        debt = max(charge.amount - charge.paid_amount, Decimal(0))
        pay = (f'<button name="operation" value="charge.{charge.id}">Записать оплату</button>'
               if debt else "")
        dates = "<br>".join(
            f"{paid_on:%d.%m.%Y} · {amount} ₽" if paid_on else f"Дата не указана · {amount} ₽"
            for paid_on, amount in info.payments.get(charge.id, ())
        ) or ("Дата не указана" if charge.paid_amount else "—")
        rows += f"""<tr><td data-label="Вид">{CHARGE_LABELS[charge.type]}</td>
<td data-label="Начислено, ₽">{charge.amount}</td><td data-label="Оплачено, ₽">{charge.paid_amount}</td>
<td data-label="Дата оплаты">{dates}</td><td data-label="Остаток, ₽">{debt}</td><td data-label="Действия" class="charge-actions"><a href="/app/finance/correct/charge/{charge.id}">Корректировка</a>
{payment_form(request, action, period, pay, value=debt) if pay else ''}</td></tr>"""
    month_form = f'<form method="get" class="month-picker" data-month-picker action="{action}"><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label><button>Показать</button></form>'
    choices = ""
    if active:
        try:
            balance, rent = await estimate_period(db, lease, period, charges)
        except terms.ReviewRequired as exc:
            choices = f'<p class="panel" role="alert">{e(exc)} Проверьте договор и показания.</p>'
            balance = Decimal(0)
            rent = debt_total(charges, ChargeType.rent)
            if not any(c.type == ChargeType.rent for c in charges):
                try:
                    rent = await terms.rent(db, request[ctx.landlord], lease, period)
                except terms.ReviewRequired:
                    rent = Decimal(0)
        month_buttons = '<button name="operation" value="period">Оплатить месяц</button>'
        rent_button = '<button name="operation" value="rent">Оплатить только аренду</button>'
        arbitrary = '<button name="operation" value="arbitrary">Записать поступление по договору</button>'
        electricity = '<button name="operation" value="electricity">Записать оплату электричества</button>'
        choices += f"""<section class="panel"><h2>Поступления</h2><div class="grid">
{payment_form(request, action, period, month_buttons, expected=balance)}
{payment_form(request, action, period, rent_button, expected=rent, description="К оплате за аренду")}
{payment_form(request, action, period, electricity)}
{payment_form(request, action, period, arbitrary)}</div></section>"""
    due = f"<p>Срок оплаты аренды — <strong>{info.due:%d.%m.%Y}</strong></p>" if info.due else ""
    end_note = f" · Окончание {lease.end_date:%d.%m.%Y}" if lease.end_date else ""
    table = f"""<div class="table-wrap report-table">
<table><thead><tr><th>Вид</th><th>Начислено, ₽</th><th>Оплачено, ₽</th><th>Дата оплаты</th><th>Остаток, ₽</th><th>Действия</th>
</tr></thead><tbody>{rows}</tbody></table></div>""" if rows else f"<p>За {period:%m.%Y} начислений нет.</p>"
    return page("Договор", f"""<div class="section-head"><div><h1>{e(tenant)}</h1><p>Договор № {e(lease.contract_no)}{end_note}</p></div>
{month_form}</div><div class="stack" data-contract-content><section class="panel"><h2>Начисления за {period:%m.%Y}</h2>{due}{table}</section>{choices}</div>""", signed_in=True)


def payment_form(request, action, period, button, *, value=None, expected=None, description="К оплате за месяц"):
    if expected is not None and expected <= 0:
        return ""
    key = request[ctx.new_submission](action)
    fields = (f'<input type="hidden" name="expected" value="{expected}"><p>{description}: <strong>{expected} ₽</strong></p>'
              if expected is not None else
              f'<label>Сумма, ₽<input name="amount" inputmode="decimal" value="{e(value)}" required></label>')
    return f"""<form method="post" action="{action}" data-inline><input type="hidden" name="month" value="{period:%Y-%m}">
<input type="hidden" name="submission" value="{key}">{fields}{REFERENCE_FIELD}{button}</form>"""


async def record_period(db, lease, period, kind, expected, actor, current_day):
    await billing_service.create_rent_charge(db, lease, period)
    if kind is None:
        await billing_service.create_electricity_charge(db, lease, period)
    await db.flush()
    charges = await charges_for(db, lease.id, period, lock=True)
    debt = debt_total(charges, kind)
    if debt <= 0 or debt != expected:
        raise ValueError("Остаток изменился или уже оплачен. Обновите страницу.")
    await payment_service.pay_period(db, lease.id, period, confirmed_by_id=actor,
                                     today=current_day, charge_type=kind)


async def record(request):
    data = await request.post()
    operation = str(data.get("operation", ""))
    db = request[ctx.db]
    try:
        period = selected_month(data.get("month"))
        lease, _ = await lease_for(request, lock=True)
        existing_charge = re.fullmatch(r"charge\.[0-9]{1,10}", operation) is not None
        if not existing_charge and not can_pay(lease, period, today()):
            raise ValueError("Договор не действует в выбранном месяце.")
        await claim_submission(request, data, incoming=True)
        actor = request[ctx.operator_id]
        current_day = today()
        if operation in {"period", "rent"}:
            expected = amount(data.get("expected"))
            kind = ChargeType.rent if operation == "rent" else None
            await record_period(db, lease, period, kind, expected, actor, current_day)
        else:
            paid = amount(data.get("amount"))
            if paid <= 0:
                raise ValueError("Укажите положительную сумму.")
            if operation == "arbitrary":
                await db.execute(select(Charge.id).where(Charge.lease_id == lease.id).order_by(Charge.id).with_for_update())
                payment = await payment_service.register_payment(db, lease.id, paid, payment_date=current_day)
                payment.period = period
                await db.flush()
                await payment_service.confirm_payment(db, payment, actor, current_day)
            elif operation == "electricity":
                result = await payment_service.pay_electricity(
                    db, lease, period, paid, confirmed_by_id=actor, today=current_day,
                )
                if result.get("already_paid"):
                    raise ValueError("Электричество за этот месяц уже оплачено.")
            elif re.fullmatch(r"charge\.[0-9]{1,10}", operation):
                charge_id = int(operation.partition(".")[2])
                charges = await charges_for(db, lease.id, period, lock=True)
                charge = next((item for item in charges if item.id == charge_id), None)
                if charge is None or not 0 < paid <= charge.amount - charge.paid_amount:
                    raise ValueError("Сумма превышает текущий остаток начисления.")
                await payment_service.pay_charge(db, charge, paid, confirmed_by_id=actor, today=current_day)
            else:
                raise ValueError("Выберите способ оплаты.")
    except ValueError as exc:
        await db.rollback()
        return form_error(str(exc))
    await db.commit()
    return web.HTTPSeeOther(f"/app/finance/contracts/{lease.id}?month={period:%Y-%m}")


async def adjustment_target(request, *, lock=False):
    kind = request.match_info["kind"]
    db = request[ctx.db]
    record_id = int(request.match_info["id"])
    if kind == "expense":
        query = select(Expense).where(Expense.id == record_id, Expense.landlord_id == request[ctx.landlord])
    else:
        query = select(Charge).join(Lease).join(Tenant).where(
            Charge.id == record_id, Tenant.landlord_id == request[ctx.landlord],
        )
    record = await db.scalar(query.with_for_update(of=Expense if kind == "expense" else Charge) if lock else query)
    if record is None:
        raise web.HTTPNotFound()
    return kind, record


async def correction(request):
    kind, record = await adjustment_target(request)
    label = EXPENSES[record.category] if kind == "expense" else CHARGE_LABELS[record.type]
    return page("Корректировка", f"""<h1>Корректировка</h1><section class="panel">
<p>{label} · {record.period:%m.%Y}</p><form method="post">
<input type="hidden" name="previous" value="{record.amount}">
<label>Новая сумма, ₽<input inputmode="decimal" name="amount" value="{record.amount}" required></label>
<label>Причина<textarea name="reason" maxlength="500" required></textarea></label>
<button>Сохранить корректировку</button></form></section>""", signed_in=True)


async def save_correction(request):
    kind, record = await adjustment_target(request, lock=True)
    data = await request.post()
    db = request[ctx.db]
    try:
        new_amount = amount(data.get("amount"))
        reason = str(data.get("reason", "")).strip()
        if not 0 < len(reason) <= 500:
            raise ValueError("Укажите причину корректировки.")
        if amount(data.get("previous")) != record.amount:
            raise ValueError("Сумма изменилась. Откройте запись заново.")
        if new_amount != record.amount:
            await adjustment_service.correct_amount(
                db, landlord_id=request[ctx.landlord], user_id=request[ctx.operator_id],
                entity_type=kind, entity_id=record.id, new_amount=new_amount, reason=reason, today=today(),
            )
    except ValueError as exc:
        await db.rollback()
        return form_error(str(exc))
    await db.commit()
    return web.HTTPSeeOther(f"/app/finance?month={record.period:%Y-%m}")
