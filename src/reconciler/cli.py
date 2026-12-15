import csv
import json
from datetime import date
from pathlib import Path

import click
from flask import Flask, current_app
from sqlalchemy import select

from . import services
from .db import create_tables, get_session
from .models import Transaction
from .money import to_minor
from .parser import MAX_ID_DIGITS, too_many_digits


def register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db_command() -> None:
        """Create the tables (safe to run more than once)."""
        create_tables(current_app)
        click.echo("database ready")

    @app.cli.command("seed-demo")
    @click.argument("csv_path", default="samples/transactions.csv", type=click.Path(exists=True, path_type=Path))
    def seed_demo(csv_path: Path) -> None:
        """Load our side of the books from a CSV file (skips references already stored)."""
        session = get_session()
        known = set(session.scalars(select(Transaction.reference)))
        added = 0
        with csv_path.open(newline="", encoding="utf-8") as handle:
            for line, row in enumerate(csv.DictReader(handle), start=2):
                if too_many_digits(row["reference"]):
                    raise click.ClickException(f"line {line}: the reference has more than {MAX_ID_DIGITS} digits")
                if row["reference"] in known:
                    continue
                session.add(
                    Transaction(
                        reference=row["reference"],
                        acquirer=row["acquirer"],
                        business_date=date.fromisoformat(row["business_date"]),
                        merchant=row["merchant"],
                        amount_minor=to_minor(row["amount"], row["currency"]),
                        currency=row["currency"],
                        card_last4=row["card_last4"],
                    )
                )
                added += 1
        session.commit()
        click.echo(f"added {added} transactions")

    @app.cli.command("import-folder")
    @click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
    def import_folder_command(folder: Path) -> None:
        """Import every settlement file in a folder: the standalone nightly process."""
        report = services.import_folder(get_session(), folder, current_app.config["MAX_FILE_BYTES"])
        click.echo(json.dumps(report, indent=2))
