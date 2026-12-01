# syntax=docker/dockerfile:1

# ---- Build: install locked dependencies and collect static files ----
FROM python:3.14-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.2 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY . .

# Git on Windows can drop the executable bit, so set it here.
RUN chmod +x /app/docker/entrypoint.sh

# collectstatic needs settings to load, not a real database or secret.
RUN DJANGO_SETTINGS_MODULE=config.settings.production \
    DJANGO_SECRET_KEY=collectstatic-only \
    DATABASE_URL=sqlite:////tmp/build.sqlite3 \
    ALLOWED_HOSTS=localhost \
    CSRF_TRUSTED_ORIGINS=http://localhost \
    /app/.venv/bin/python manage.py collectstatic --noinput

# ---- Dev: Django's live-reloading server, with the code mounted in ----
# Used by the `dev` service in compose.yaml; never published. The virtualenv
# lives outside /app so mounting the project folder doesn't hide it.
FROM python:3.14-slim AS dev

COPY --from=ghcr.io/astral-sh/uv:0.13.2 /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.development

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project

EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py seed_demo && exec python manage.py runserver 0.0.0.0:8000"]

# ---- Runtime: just Python, the virtualenv and the app ----
FROM python:3.14-slim AS runtime

LABEL org.opencontainers.image.title="StreetFix" \
      org.opencontainers.image.description="Council street-repair app: resident reports, dispatch, officer field app and review" \
      org.opencontainers.image.source="https://github.com/say3dd/streetfix-solo" \
      org.opencontainers.image.licenses="MIT"

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production \
    PORT=8000

RUN groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --home-dir /app app

WORKDIR /app
COPY --from=build --chown=app:app /app /app
RUN mkdir -p /app/media && chown app:app /app /app/media

USER app
EXPOSE 8000
VOLUME ["/app/media"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/healthz/', timeout=4)"

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["sh", "-c", "exec gunicorn config.wsgi --bind 0.0.0.0:${PORT} --workers ${WEB_CONCURRENCY:-2} --access-logfile - --forwarded-allow-ips '*'"]
