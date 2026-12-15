import pytest

from reconciler.money import MoneyError, format_minor, to_minor


@pytest.mark.parametrize(
    ("amount", "currency", "expected"),
    [
        ("125.50", "EUR", 12550),
        ("125.5", "EUR", 12550),
        ("0.01", "USD", 1),
        ("18.500", "JOD", 18500),
        ("7.25", "JOD", 7250),
        ("100", "JPY", 100),
    ],
)
def test_converts_to_minor_units(amount, currency, expected):
    assert to_minor(amount, currency) == expected


@pytest.mark.parametrize(
    ("amount", "currency"),
    [("1.5", "JPY"), ("10.001", "EUR"), ("abc", "EUR"), ("-1.00", "EUR"), ("NaN", "EUR"), ("1.00", "XYZ")],
)
def test_rejects_amounts_that_cannot_be_exact(amount, currency):
    with pytest.raises(MoneyError):
        to_minor(amount, currency)


def test_formats_minor_units_for_people():
    assert format_minor(1234567, "EUR") == "12,345.67 EUR"
    assert format_minor(18500, "JOD") == "18.500 JOD"
    assert format_minor(100, "JPY") == "100 JPY"
