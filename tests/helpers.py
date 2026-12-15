from collections import Counter
from pathlib import Path

from reconciler.money import CURRENCY_EXPONENTS, MoneyError, format_minor, to_minor

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def record(ref: str, amount: str, currency: str = "EUR", pan: str = "411111******1111", auth: str = "A1B2C3") -> str:
    return f"TXN|REF={ref}|PAN={pan}|AMT={amount}|CUR={currency}|AUTH={auth}"


def settlement(
    records: list[str],
    acquirer: str = "NORTHBANK",
    day: str = "2026-12-14",
    batch: str = "000123",
    count: int | None = None,
    totals: str | None = None,
) -> str:
    """Builds a settlement file. The trailer is computed from the records unless count or totals are forced."""
    if totals is None:
        sums: Counter[str] = Counter()
        for r in records:
            fields = dict(part.split("=", 1) for part in r.split("|")[1:] if "=" in part)
            if "AMT" in fields and fields.get("CUR") in CURRENCY_EXPONENTS:
                try:
                    sums[fields["CUR"]] += to_minor(fields["AMT"], fields["CUR"])
                except MoneyError:
                    continue  # a deliberately broken amount; the parser must reject it, not this helper
        totals = ";".join(f"{c}:{format_minor(sums[c], c).split()[0].replace(',', '')}" for c in sorted(sums))
    count = len(records) if count is None else count
    lines = [f"HDR|ACQ={acquirer}|DATE={day}|BATCH={batch}", *records, f"TRL|COUNT={count}|TOTALS={totals}"]
    return "\n".join(lines) + "\n"


def gql(client, query: str, **variables):
    response = client.post("/graphql", json={"query": query, "variables": variables})
    assert response.status_code == 200, response.data
    return response.get_json()
