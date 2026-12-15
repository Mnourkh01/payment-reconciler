import csv
import hmac
import io
from pathlib import Path

from flask import Blueprint, Response, current_app, jsonify, request
from sqlalchemy import select, text
from werkzeug.exceptions import HTTPException

from . import services
from .db import get_session
from .models import Discrepancy, SettlementBatch
from .money import format_minor

bp = Blueprint("rest", __name__)

# A spreadsheet runs a cell that starts with one of these as a formula, so exported text is defused.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def batch_json(batch: SettlementBatch) -> dict:
    return {
        "id": batch.id,
        "acquirer": batch.acquirer,
        "businessDate": batch.business_date.isoformat(),
        "batchNumber": batch.batch_number,
        "fileName": batch.file_name,
        "recordCount": batch.record_count,
        "matchedCount": batch.matched_count,
        "discrepancyCount": len(batch.discrepancies),
        "openCount": sum(1 for d in batch.discrepancies if not d.resolved),
    }


def http_error(exc: HTTPException):
    message = "Unexpected error." if exc.code == 500 else exc.description
    response = jsonify({"error": message})
    response.status_code = exc.code
    for name, value in exc.get_headers():
        if name.lower() != "content-type":
            response.headers.add(name, value)  # keeps Allow on a 405, for example
    return response


@bp.errorhandler(services.DomainError)
def domain_error(exc: services.DomainError):
    body = {"error": str(exc)}
    if getattr(exc, "line", None):
        body["line"] = exc.line
    return jsonify(body), exc.status


@bp.errorhandler(Exception)
def unexpected_error(exc: Exception):
    if isinstance(exc, HTTPException):
        return http_error(exc)
    current_app.logger.exception("request failed")
    return jsonify({"error": "Unexpected error."}), 500


@bp.get("/health")
def health():
    try:
        get_session().execute(text("SELECT 1"))
    except Exception:
        current_app.logger.exception("health check: database unreachable")
        return jsonify({"status": "degraded", "database": "unreachable"}), 503
    return jsonify({"status": "ok", "database": "ok"})


@bp.post("/api/settlements")
def upload_settlement():
    if request.mimetype == "multipart/form-data":
        upload = request.files.get("file")
        name, content = (upload.filename or "upload.txt", upload.read()) if upload else ("", b"")
    else:
        # Any other content type (text/plain, or curl's default form type with --data-binary) is the file itself.
        name, content = request.args.get("name", "upload.txt"), request.get_data()
    if not content:
        raise services.InvalidFile("send the settlement file as multipart field 'file' or as the request body")
    outcome = services.import_settlement(get_session(), name, content, current_app.config["MAX_FILE_BYTES"])
    return jsonify({"batch": batch_json(outcome.batch), "alreadyImported": outcome.already_imported}), (
        200 if outcome.already_imported else 201
    )


@bp.get("/api/batches/<int:batch_id>/discrepancies.csv")
def export_discrepancies(batch_id: int):
    session = get_session()
    batch = session.get(SettlementBatch, batch_id)
    if batch is None:
        raise services.NotFound(f"batch {batch_id} does not exist")

    def safe(value: object) -> str:
        cell = "" if value is None else str(value)
        return "'" + cell if cell.startswith(FORMULA_PREFIXES) else cell

    def money(value: int | None, currency: str | None) -> str:
        return "" if value is None or currency is None else format_minor(value, currency)

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["kind", "reference", "expected", "settled", "note", "status", "resolution note"])
    rows = session.scalars(select(Discrepancy).where(Discrepancy.batch_id == batch_id).order_by(Discrepancy.id))
    for d in rows:
        writer.writerow(
            [
                safe(d.kind),
                safe(d.reference),
                money(d.expected_minor, d.expected_currency),
                money(d.settled_minor, d.settled_currency),
                safe(d.note),
                "resolved" if d.resolved else "open",
                safe(d.resolution_note),
            ]
        )
    filename = f"discrepancies-{batch.acquirer}-{batch.business_date.isoformat()}.csv"
    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.post("/api/jobs/import-inbox")
def import_inbox():
    """Called by the scheduler (Kestra, cron) every night. Disabled unless JOB_TOKEN is set."""
    token = current_app.config.get("JOB_TOKEN")
    if not token:
        raise services.NotFound("the job endpoint is disabled")
    sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(sent.encode(), token.encode()):
        return jsonify({"error": "invalid job token"}), 401
    folder = Path(current_app.config["INBOX_DIR"])
    if not folder.is_dir():
        raise services.NotFound(f"inbox folder {folder} does not exist")
    report = services.import_folder(get_session(), folder, current_app.config["MAX_FILE_BYTES"])
    return jsonify({"files": report})
