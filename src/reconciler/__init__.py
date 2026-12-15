"""Payment Reconciler: checks a bank's daily settlement file against the payments we recorded."""

import os

from flask import Flask, jsonify, request, send_from_directory
from strawberry.flask.views import GraphQLView
from strawberry.flask.views import HTTPException as GraphQLHTTPError
from werkzeug.exceptions import HTTPException

from .cli import register_cli
from .db import init_db
from .graphql_api import schema
from .rest_api import bp as rest_bp
from .rest_api import http_error

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
CSP = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


class JSONGraphQLView(GraphQLView):
    """Strawberry answers request-level errors (bad JSON, no query) in plain text; this keeps them JSON."""

    def dispatch_request(self):
        try:
            return self.run(request=request)
        except GraphQLHTTPError as exc:
            return jsonify({"error": exc.reason}), exc.status_code


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE_URL=os.environ.get("DATABASE_URL", "sqlite:///reconciler.db"),
        MAX_FILE_BYTES=int(os.environ.get("MAX_FILE_BYTES", 1_000_000)),
        JOB_TOKEN=os.environ.get("JOB_TOKEN") or None,
        INBOX_DIR=os.environ.get("INBOX_DIR", "inbox"),
        GRAPHQL_IDE=os.environ.get("GRAPHQL_IDE", "true").lower() == "true",
    )
    if overrides:
        app.config.update(overrides)
    app.config["MAX_CONTENT_LENGTH"] = app.config["MAX_FILE_BYTES"] + 64 * 1024

    init_db(app)
    register_cli(app)
    app.register_blueprint(rest_bp)
    app.register_error_handler(HTTPException, http_error)
    app.add_url_rule(
        "/graphql",
        view_func=JSONGraphQLView.as_view(
            "graphql", schema=schema, graphql_ide="graphiql" if app.config["GRAPHQL_IDE"] else None
        ),
    )

    @app.get("/")
    def dashboard():
        return send_from_directory(app.static_folder, "index.html")

    @app.before_request
    def refuse_cross_site_posts():
        # Browsers label every request with Sec-Fetch-Site. A POST started by another site (a forged upload
        # while the analyst is signed in) is refused; scripts and schedulers send no such header.
        if request.method == "POST" and request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return jsonify({"error": "cross-site requests are not allowed"}), 403
        return None

    @app.after_request
    def security_headers(response):
        response.headers.update(SECURITY_HEADERS)
        # The GraphiQL page (GET /graphql) loads its scripts from a CDN, so only it skips the strict policy.
        if not (request.path == "/graphql" and request.method == "GET"):
            response.headers.setdefault("Content-Security-Policy", CSP)
        return response

    return app
