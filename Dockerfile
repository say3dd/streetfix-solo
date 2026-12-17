# syntax=docker/dockerfile:1

# Stages are ordered so each layer only rebuilds when its own inputs change:
#   deps    the virtualenv: only when pyproject.toml or uv.lock change
#   static  collectstatic: only when settings, app code or static/ change
#   runtime code is copied last and on its own, so a code change only
#           rebuilds that small layer, not the virtualenv underneath it.

# ---- Base: Python and uv, shared by the dependency and dev stages ----
FROM python:3.14-slim AS uv-base

COPY --from=ghcr.io/astral-sh/uv:0.13.2 /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# ---- Dependencies: the production virtualenv ----
# The lock files are bind-mounted rather than copied, so they don't add a
# layer; the step still reruns whenever their contents change.
FROM uv-base AS deps

ENV UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --frozen --no-dev --no-install-project

# ---- Static files: collected from settings, the apps and static/ ----
# Only what collectstatic reads is copied, so editing templates, docs or
# the entrypoint doesn't rerun it. A new Django app needs adding here.
FROM deps AS static

COPY manage.py ./
COPY config config
COPY employees employees
COPY user_reports user_reports
COPY static static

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
FROM uv-base AS dev

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.development

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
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
    && useradd --system --uid 1000 --gid app --home-dir /app app \
    && install -d -o app -g app /app /app/media

WORKDIR /app

# Least to most often changed.
COPY --from=deps --chown=app:app /app/.venv /app/.venv
COPY --from=static --chown=app:app /app/staticfiles /app/staticfiles
COPY --chown=app:app . /app
# Git on Windows can drop the executable bit, so set it here.
COPY --chown=app:app --chmod=755 docker/entrypoint.sh /app/docker/entrypoint.sh

USER app
EXPOSE 8000
VOLUME ["/app/media"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/healthz/', timeout=4)"

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["sh", "-c", "exec gunicorn config.wsgi --bind 0.0.0.0:${PORT} --workers ${WEB_CONCURRENCY:-2} --access-logfile - --forwarded-allow-ips '*'"]
