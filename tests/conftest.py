import os
from datetime import date

import pytest

from reconciler import create_app
from reconciler.db import create_tables, drop_tables, get_session
from reconciler.models import Transaction


@pytest.fixture
def app(tmp_path):
    # CI sets TEST_DATABASE_URL to a real PostgreSQL; locally the same tests run on SQLite.
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": url,
            "INBOX_DIR": str(inbox),
            "JOB_TOKEN": "test-job-token",
            "MAX_FILE_BYTES": 20_000,
        }
    )
    drop_tables(app)
    create_tables(app)
    yield app
    drop_tables(app)
    app.extensions["db_engine"].dispose()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def ledger(app):
    """Our side of the books for NORTHBANK on 2026-12-14."""

    def add(*rows: tuple[str, int, str]):
        with app.app_context():
            session = get_session()
            for reference, amount_minor, currency in rows:
                session.add(
                    Transaction(
                        reference=reference,
                        acquirer="NORTHBANK",
                        business_date=date(2026, 12, 14),
                        merchant="Test merchant",
                        amount_minor=amount_minor,
                        currency=currency,
                        card_last4="1111",
                    )
                )
            session.commit()

    return add
