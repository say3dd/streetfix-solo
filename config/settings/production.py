"""Production settings for the project.

Everything that differs between deployments comes from environment
variables, so the same Docker image runs behind HTTPS in the cloud and on
plain HTTP on a laptop.
"""

import os

import dj_database_url

from config.env import env_bool, env_list, smtp_mailers

from .base import *

DEBUG = False

# If these environment variables are not configured, end immediately
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DATABASE_URL = os.environ["DATABASE_URL"]
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")


DATABASES = {
    "default": dj_database_url.config(
        conn_max_age=600,
        conn_health_checks=True,
        ssl_require=env_bool("DATABASE_SSL_REQUIRE", default=True),
    ),
}


# Production security. Turn DJANGO_HTTPS off only when running locally
# without TLS, for example with `docker compose --profile app up`.
HTTPS = env_bool("DJANGO_HTTPS", default=True)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = HTTPS
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
# SECURE_HSTS_SECONDS = 31536000

# Serve uploaded photos from the app itself when there is no Cloudinary,
# such as a single self-hosted container with a media volume.
SERVE_MEDIA = env_bool("DJANGO_SERVE_MEDIA", default=False)


# Logging: everything goes to stdout so the container platform collects it.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
    },
}


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

# Any SMTP email service, set with EMAIL_HOST and friends. Without one,
# sends fail and are logged; the report or job update still goes through.
MAILERS = smtp_mailers()
