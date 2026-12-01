#!/bin/sh
# Prepare the database, then hand over to the main command (gunicorn).
set -e

if [ "${DJANGO_MIGRATE:-true}" = "true" ]; then
    python manage.py migrate --noinput
fi

if [ "${DJANGO_SEED_DEMO:-false}" = "true" ]; then
    python manage.py seed_demo
fi

exec "$@"
