"""Сервис корректировок доходов/расходов за любой месяц с аудит-логом (ТЗ п.13)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.enums import ChargeStatus
from app.db.models import Adjustment, Charge, Expense, Lease, Tenant
from app.domain.allocation import charge_status
from app.domain.money import stored_amount

# Разрешённые сущности для корректировки: тип -> (модель, поле суммы)
_ENTITIES = {
    "charge": (Charge, "amount"),
    "expense": (Expense, "amount"),
}


async def _log(
    session: AsyncSession,
    *,
    landlord_id: int,
    user_id: int | None,
    entity_type: str,
    entity_id: int,
    field: str,
    old_value,
    new_value,
    reason: str | None,
) -> Adjustment:
    adj = Adjustment(
        landlord_id=landlord_id,
        user_id=user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        old_value=str(old_value),
        new_value=str(new_value),
        reason=reason,
    )
    session.add(adj)
    return adj


async def correct_amount(
    session: AsyncSession,
    *,
    landlord_id: int,
    user_id: int | None,
    entity_type: str,
    entity_id: int,
    new_amount: Decimal,
    today: date | None = None,
    reason: str | None = None,
) -> Adjustment:
    """Меняет сумму начисления/расхода и пишет запись в аудит.

    entity_type: 'charge' (доход/начисление) или 'expense' (расход).
    """
    if entity_type not in _ENTITIES:
        raise ValueError(f"Недопустимый тип для корректировки: {entity_type}")

    model, field = _ENTITIES[entity_type]
    new_amount = stored_amount(new_amount)
    if new_amount < 0:
        raise ValueError("Сумма не может быть отрицательной.")
    await session.flush()
    query = select(model).where(model.id == entity_id)
    if model is Charge:
        query = query.join(Lease).join(Tenant).where(Tenant.landlord_id == landlord_id)
    else:
        query = query.where(Expense.landlord_id == landlord_id)
    obj = await session.scalar(query.with_for_update(of=model).execution_options(populate_existing=True))
    if obj is None:
        raise ValueError(f"{entity_type} c id={entity_id} не найден")

    old_amount = getattr(obj, field)
    setattr(obj, field, new_amount)
    if isinstance(obj, Charge) and obj.status != ChargeStatus.draft:
        day = today or datetime.now(ZoneInfo(get_settings().timezone)).date()
        obj.status = charge_status(new_amount, obj.paid_amount, obj.due_date, day,
                                   already_sent=obj.status == ChargeStatus.sent)

    return await _log(
        session,
        landlord_id=landlord_id,
        user_id=user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        old_value=old_amount,
        new_value=new_amount,
        reason=reason,
    )
