from __future__ import annotations

from decimal import Decimal
from django import template

register = template.Library()


@register.filter
def fmt_money(value) -> str:
    """Форматирует суммы с пробелами между разрядами: 2533761 -> '2 533 761 ₸'."""
    if value is None or value == "":
        return "0 ₸"
    try:
        num = int(round(Decimal(str(value))))
    except Exception:
        return f"{value} ₸"
    return f"{num:,}".replace(",", "\u00a0") + "\u00a0₸"


@register.filter
def fmt_num(value, decimals: int = 0) -> str:
    """Форматирует числа с пробелами и запятой: 420.5 -> '420,5'."""
    if value is None or value == "":
        return "0"
    try:
        dec = Decimal(str(value))
    except Exception:
        return str(value)
    if int(decimals) <= 0:
        return f"{int(round(dec)):,}".replace(",", "\u00a0")
    formatted = f"{dec:,.{int(decimals)}f}"
    return formatted.replace(",", "\u00a0").replace(".", ",")
