"""Денежные хелперы: округление до копеек."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENTS = Decimal("0.01")


def money(value: Decimal | int | float | str) -> Decimal:
    """Приводит значение к денежному Decimal с округлением до копеек (полукруг вверх)."""
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError("Требуется конечная сумма.")
    try:
        return value.quantize(CENTS, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("Слишком большая сумма.") from exc


def stored_amount(value: Decimal) -> Decimal:
    amount = money(value)
    if value < 0 or amount >= Decimal("10000000000"):
        raise ValueError("Сумма вне диапазона NUMERIC(12,2).")
    return amount
