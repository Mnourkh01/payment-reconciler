FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

COPY samples ./samples
RUN useradd --create-home --uid 10001 app && mkdir -p /app/inbox && chown app /app/inbox
USER app

ENV FLASK_APP=reconciler INBOX_DIR=/app/inbox
EXPOSE 8000

CMD ["sh", "-c", "flask init-db && exec gunicorn --bind 0.0.0.0:8000 --workers 2 --access-logfile - 'reconciler:create_app()'"]
