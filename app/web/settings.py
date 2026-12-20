"""Настройки учёта и административный сброс тестовых записей."""
import re
from decimal import Decimal

from aiohttp import web
from sqlalchemy import select, func

from app.db.models import FinancialTerm, Landlord
from app.services import terms
from app.db.seed_defaults import DEFAULT_SETTINGS
from app.services import reset_service, settings_service
from app.web import context as ctx, revisions
from app.web.finance import claim_submission, form_error, today
from app.web.pages import e, page
from app.web.payments import selected_month

EDITABLE = {
    "electricity_tariff": "Тариф, ₽/кВт·ч",
    "electricity_coeff": "Коэффициент электричества",
    "penalty_rate": "Ставка пени, % в день",
    "server_cost": "Серверная, ₽ в месяц",
    "salary_cost": "Зарплаты, ₽ в месяц",
}


async def reset_form(request):
    if not request[ctx.is_admin] or not await reset_service.reset_allowed(request[ctx.db]):
        return ""
    return f"""<details class="panel"><summary>Сброс тестовых данных</summary>
<p>Будут удалены отметки оплат, свободные поступления и начисленная пеня за выбранный период.
Начисления аренды и электричества сохранятся. Действие необратимо.</p>
<form method="post" action="/app/settings/reset">
<input type="hidden" name="submission" value="{request[ctx.new_submission]('/app/settings/reset')}">
<label>Период<select name="scope"><option value="month">За указанный месяц</option><option value="all">За всё время</option></select></label>
<label>Месяц<input type="month" name="month" value="{today():%Y-%m}"></label>
<label>Введите СБРОС<input name="confirmation" required autocomplete="off"></label>
<button>Подтвердить сброс</button></form></details>"""


async def revision(db, owner):
    return str(await db.scalar(select(func.max(FinancialTerm.id)).where(FinancialTerm.landlord_id == owner,
        FinancialTerm.key.in_([*EDITABLE, "penalty_enabled"]))) or 0)


async def index(request):
    db, landlord = request[ctx.db], request[ctx.landlord]
    current_revision = await revision(db, landlord)
    controls = []
    enabled = await settings_service.get_setting(db, landlord, "penalty_enabled") == "1"
    for key, title in EDITABLE.items():
        current = await settings_service.get_setting(db, landlord, key)
        if current is None:
            current = DEFAULT_SETTINGS[key][0]
        controls.append(f'<label>{e(title)}<input name="{key}" value="{e(current)}" inputmode="decimal" required></label>')
    if not request[ctx.is_admin]:
        return page("Настройки", '<h1>Настройки учёта</h1><p>Изменение доступно администратору.</p>'
                    + '<fieldset disabled>' + ''.join(controls) + '</fieldset>'
                    + ('Пеня включена' if enabled else 'Пеня выключена'), signed_in=True)
    return page("Настройки", f"""<h1>Настройки учёта</h1><div class="stack"><section class="panel">
<form method="post">{revisions.field(current_revision)}
<p>Ставки и расходы действуют с {terms.month():%m.%Y}. Предыдущие месяцы не изменяются.</p><div class="grid">{''.join(controls)}</div>
<label>Начисление пени<select name="penalty_enabled">
<option value="0" {'' if enabled else 'selected'}>Выключено</option>
<option value="1" {'selected' if enabled else ''}>Включено</option></select></label>
<p>Если включить пеню, следующий ежедневный расчёт учтёт просрочку за прошлые периоды.</p>
<button>Сохранить настройки</button></form></section>{await reset_form(request)}</div>""", signed_in=True)


async def save(request):
    db, landlord = request[ctx.db], request[ctx.landlord]
    data = await request.post()
    values = {}
    for key, label in EDITABLE.items():
        raw = str(data.get(key, "")).strip().replace(",", ".")
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,4})?", raw):
            return form_error(f"Проверьте значение «{label}».")
        if key in {"server_cost", "salary_cost"} and Decimal(raw) >= Decimal("9999999999.995"):
            return form_error("Слишком большая сумма расхода.")
        values[key] = str(Decimal(raw))
    penalty = data.get("penalty_enabled")
    if penalty not in {"0", "1"}:
        return form_error("Выберите режим начисления пени.")
    # Сериализуем сохранение набора веб-настроек для одного владельца.
    await db.execute(select(Landlord.id).where(Landlord.id == landlord).with_for_update())
    revisions.verify(data, await revision(db, landlord), request.path)
    for key, value in {**values, "penalty_enabled": penalty}.items():
        await settings_service.set_setting(db, landlord, key, value)
    await db.commit()
    return web.HTTPSeeOther("/app/settings")


async def reset(request):
    if not request[ctx.is_admin] or not await reset_service.reset_allowed(request[ctx.db]):
        raise web.HTTPForbidden()
    data = await request.post()
    try:
        if data.get("confirmation") != "СБРОС" or data.get("scope") not in {"month", "all"}:
            raise ValueError("Подтвердите период и введите СБРОС.")
        period = selected_month(data.get("month")) if data["scope"] == "month" else None
        await claim_submission(request, data)
    except ValueError as exc:
        return form_error(str(exc))
    db = request[ctx.db]
    await reset_service.reset_finances(db, request[ctx.landlord], period, today())
    await db.commit()
    return web.HTTPSeeOther("/app/settings")
