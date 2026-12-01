# StreetFix (solo rebuild)

StreetFix is a street-repair app for a council. Residents report problems such as potholes, broken street lights and fly-tipping. Staff triage the reports, send officers out and check the work before a job is closed.

This repository is my solo rebuild. It starts with the workforce side, the part I wrote in the original group project, and will grow to cover the whole app.

## What's here

The language used throughout the code: a resident sends a **user report**, the council works on a **job**, and an officer records each site **visit**.

**Public pages** (the `user_reports` app)

- A landing page at `/` that says what the site is for, lists the kinds of problem people can report, points emergencies to 999, and leads to the form.
- The report form at `/report/new/`. Residents choose the problem type, describe it, drop a pin on the map (or use their device location), add up to 3 photos and optionally leave contact details.
- Each report gets a readable reference such as `SF-7K2Q9M`, shown on the confirmation page.
- Reports are saved as `UserReport` and `UserReportPhoto`. Turning a report into a job (triage) isn't built yet, so new reports wait with no job. Staff can read them in the admin.

**Manager pages** (`/employees/`)

- Operations overview: today's job flow by stage, jobs that need attention, and what each officer is working on.
- Dispatch: give a job one case officer plus any number of support workers, take people off a job, and see the assignment history.
- Review: read the officer's visit report, then approve and close the job or send it back with a note.

**Officer phone app** (`/employees/my-jobs/`)

- My jobs in route order from the depot, with travel and finish-time estimates, plus a map view.
- Arriving on site, a before photo (or a reason there isn't one), the completion report and a case-note summary before submitting.
- An AI before/after photo check that uses the Anthropic SDK (`claude-opus-5-5`). It only runs when `ANTHROPIC_API_KEY` is set.

**Stand-ins for parts not rebuilt yet.** Each is kept as small as possible:

| Stand-in | Why it exists |
| --- | --- |
| `config.context_processors.site_branding` | Page titles and the sidebar show `SITE_NAME`. The theme comes from `static/css/theme.css`. |
| Staff sign-in with django-allauth (email login, no sign-up) and django-glrm | Every page except sign-in and the home page needs a login. |

## Quick start

You only need Docker Desktop. From this folder:

```powershell
.\run.ps1
```

That starts PostgreSQL, pgAdmin and Django's development server in Docker, applies migrations and loads the demo data. Saving a file reloads the server.

- The app: http://localhost:8000
- The database in your browser (pgAdmin, already connected, no login): http://localhost:5050

Other options:

| Command | What it does |
| --- | --- |
| `.\run.ps1 -Local` | Dev server on your machine instead (needs uv), database in Docker |
| `.\run.ps1 -Prod` | The published production image, as anyone would run it (`-Build` builds it from this folder) |
| `.\run.ps1 -Admin` | Create an admin login for `/site-admin/` |
| `.\run.ps1 -Sql` | Open a SQL prompt on the database |
| `.\run.ps1 -Pgadmin` | Just the database and pgAdmin |
| `.\run.ps1 -Stop` | Stop everything; the data is kept |

If Windows blocks the script, run it with `powershell -ExecutionPolicy Bypass -File .\run.ps1`.

## Running it with Docker

The app is published as a Docker image, `ghcr.io/say3dd/streetfix-solo`, with every dependency inside. It needs a PostgreSQL database, and `compose.yaml` runs the two together:

```powershell
$env:DJANGO_SECRET_KEY = "$(New-Guid)$(New-Guid)"   # or put it in .env
$env:DJANGO_SEED_DEMO = "true"                       # optional: demo staff, jobs and reports
docker compose --profile app up -d --wait
```

Then open http://localhost:8000. The container runs the migrations each time it starts, and data is kept in the `pgdata` (database) and `media` (photos) volumes. To build the image from this folder instead of pulling it, add `--build`. To stop, run `docker compose --profile app down`; adding `-v` also deletes the data.

The image runs `config.settings.production` with gunicorn as a non-root user, and serves static files with WhiteNoise. `/healthz/` returns 200 when the app can reach the database and 503 when it can't, which Docker's own health check and uptime monitors can use. These environment variables control it:

| Variable | Required | Meaning |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | Yes | Signs sessions and tokens. |
| `DATABASE_URL` | Yes | PostgreSQL connection string. |
| `ALLOWED_HOSTS` | Yes | Comma-separated host names. |
| `CSRF_TRUSTED_ORIGINS` | Yes | Comma-separated origins with the scheme. |
| `DJANGO_HTTPS` | No, default `true` | Redirect to HTTPS and use secure cookies. Set `false` for plain HTTP on a laptop. |
| `DATABASE_SSL_REQUIRE` | No, default `true` | Require TLS to the database. |
| `DJANGO_SERVE_MEDIA` | No, default `false` | Serve uploaded photos from the container when there's no Cloudinary. |
| `DJANGO_MIGRATE` / `DJANGO_SEED_DEMO` | No, `true` / `false` | Run migrations / load the demo data on start. |
| `WEB_CONCURRENCY` | No, default `2` | Gunicorn worker processes. |
| `ANTHROPIC_API_KEY`, `CLOUDINARY_URL` | No | AI photo check, and photo storage on Cloudinary. |

## Running it for development

You need Python 3.14, [uv](https://docs.astral.sh/uv/) and Docker. The database is PostgreSQL 18, run from the `db` service in `compose.yaml`. Development and tests both use it, and the tests run in their own `test_streetfix` database.

```powershell
docker compose up -d --wait
uv sync
Copy-Item .env.example .env   # then set DJANGO_SECRET_KEY
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py runserver
```

`seed_demo` creates a manager (`maya`), two officers (`priya` and `tom`), six jobs at different stages from not yet triaged to awaiting approval, and eight user reports: one behind each job and two new ones with no job yet. Sign in at `/auth/login/` with `<name>@streetfix.test` and the demo password in `employees/management/commands/seed_demo.py`. Every run also marks all accounts' email addresses as verified, so run it again after creating users by hand.

Optional settings: `ANTHROPIC_API_KEY` turns on the photo check, and `CLOUDINARY_URL` stores officers' and residents' photos on Cloudinary instead of in `media/`.

## Checks

```powershell
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run djlint templates --lint
uv run djlint templates --check
```

GitHub Actions runs the same checks on every pull request and push to `main`:

- **CI** (`.github/workflows/ci.yml`): ruff, mypy and djLint, a check for missing migrations, and pytest with coverage against a PostgreSQL 18 service container.
- **Docker** (`.github/workflows/docker.yml`): builds the image, starts it with PostgreSQL through `compose.yaml` and checks `/healthz/`, the home page and the sign-in page. On `main` and `v*` tags it then publishes the image to GitHub Container Registry for amd64 and arm64, tagged `latest`, the short commit SHA and the version.

Settings are split into `base`, `development`, `testing` and `production` under `config/settings/`. Tests use the testing settings, which turn off address lookups, photo uploads and the AI check. Postgres must be running (`docker compose up -d`) before you run them. To start with a fresh database, run `docker compose down -v`.

## Still to rebuild

1. **Intake, the rest.** Residents check their report's progress, and an AI assistant fills in the same form for people who prefer to chat.
2. **Triage.** Staff turn user reports into jobs, set priority and urgency, link duplicates and pass jobs to dispatch.
3. **Analytics.** Trends in volumes, response times and outcomes.
4. **Deployment.** Terraform for cloud hosting, and monitoring. The Docker image and GitHub Actions are done.

## Licence and origin

The workforce code began in the StreetFix group project ([molly-thompson/streetfix](https://github.com/molly-thompson/streetfix)), which is MIT licensed. That copyright notice is kept in [LICENSE](LICENSE). The intake, triage and analytics parts here will be new code, not copies of the group project's versions.
