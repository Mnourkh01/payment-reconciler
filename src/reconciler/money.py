"""Money helpers.

Amounts are stored as integers in the currency's minor unit (cents, fils), never as floats,
so 0.1 + 0.2 problems cannot reach a balance.
"""

from decimal import Decimal, InvalidOperation

# ISO 4217 minor-unit exponents for the currencies this service accepts.
CURRENCY_EXPONENTS: dict[str, int] = {
    "EUR": 2,
    "USD": 2,
    "GBP": 2,
    "AED": 2,
    "JOD": 3,
    "KWD": 3,
    "JPY": 0,
}


class MoneyError(ValueError):
    """An amount or currency that cannot be represented exactly."""


def to_minor(amount: str, currency: str) -> int:
    """Convert a decimal string such as "125.50" to minor units (12550 for EUR)."""
    exponent = CURRENCY_EXPONENTS.get(currency)
    if exponent is None:
        raise MoneyError(f"unsupported currency {currency}")
    try:
        value = Decimal(amount)
    except InvalidOperation as exc:
        raise MoneyError("the amount is not a valid number") from exc
    if not value.is_finite() or value < 0:
        raise MoneyError("the amount is not a valid number")
    minor = value.scaleb(exponent)
    if minor != minor.to_integral_value():
        raise MoneyError(f"the amount has more decimals than {currency} allows ({exponent})")
    return int(minor)


def format_minor(minor: int, currency: str) -> str:
    """Format minor units for people: 12550, "EUR" -> "125.50 EUR"."""
    exponent = CURRENCY_EXPONENTS.get(currency, 2)
    value = Decimal(minor).scaleb(-exponent)
    return f"{value:,.{exponent}f} {currency}"
