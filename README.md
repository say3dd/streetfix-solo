# StreetFix (solo rebuild)

StreetFix is a street-repair app for a council. Residents report problems such as potholes, broken street lights and fly-tipping. Staff triage the reports, send officers out and check the work before a job is closed.

This repository is my solo rebuild. It starts with the workforce side, the part I wrote in the original group project, and will grow to cover the whole app.

## What's here

The language used throughout the code: a resident sends a **user report**, the council works on a **job**, and an officer records each site **visit**.

**Public pages** (the `user_reports` app)

- A landing page at `/` that says what the site is for, lists the kinds of problem people can report, points emergencies to 999, and leads to the form.
- The report form at `/report/new/`. Residents choose the problem type, describe it, drop a pin on the map (or use their device location), add up to 3 photos and optionally leave contact details.
- Each report gets a readable reference such as `SF-7K2Q9M`, shown on the confirmation page.
- Residents who leave an email and ask for updates get an email at each step they care about: received, booked in, fixed (or closed without a fix, with the reason). Each email links to a tracking page for the report, which shows the steps but never anyone's name or contact details. A report that joins a job already booked in says so. Each step is emailed once, and only forwards. An email that fails to send is logged and never stops staff updating a job.
- The confirmation page shows the email updates will go to, so a typo can be fixed there, plus the tracking link to bookmark. Every email has a link to stop them ("Not you?"), which also removes the address from the report.
- "Check a report" at `/report/track/` finds a report by its reference plus the email or phone number given with it, for anyone without the link. Tries are limited per hour, and one email address can send at most 5 reports a day.
- `python manage.py forget_old_contacts` removes contact details from reports closed more than 180 days ago, and their tracking links stop working.
- Reports are saved as `UserReport` and `UserReportPhoto`, then triaged automatically (below).

**Automatic triage** (`user_reports/triage.py`)

Every report is triaged the moment it's sent, with nobody involved:

1. **Check the problem type.** An AI model reads the description and photos and picks one of the council's problem types, or none, and says whether it's sure. It never sees the resident's name or contact details, and its answer is limited to the list of types. Residents can also pick "Not sure".
2. **Settle the type.** If the check is sure, its type is used, which sends the report to that type's department. If it agrees with the resident, the resident's type is used. If it's unsure, the report goes to the manager's **Needs a look** list. With the AI off or unreachable, the resident's choice is kept, and "Not sure" reports are placed by keyword rules when exactly one type matches.
3. **Find the job.** A report joins an open job of the same type within 50 m. Otherwise it starts a new job, already triaged and ready for dispatch, with the type's default priority and urgency. When a third resident reports the same job, its priority goes up one level.

The model can be Google Gemini (free tier, nothing to install), another hosted model with an OpenAI-style API such as Hugging Face or Groq, or a local model run by [Ollama](https://ollama.com). To use Gemini, get a key at [Google AI Studio](https://aistudio.google.com/apikey) and add `TRIAGE_AI=api` and `TRIAGE_API_KEY=<your key>` to `.env`. On Gemini's free tier, Google may use what's sent to improve its models.

Each report keeps what the resident said, what the check said and why, and what triage did. Problem types' keywords and default priority and urgency are set in the admin.

**Manager pages** (`/employees/`)

- Operations overview: today's job flow by stage, jobs that need attention, and what each officer is working on.
- Needs a look: the few reports triage couldn't place. Pick the problem type to send one to a job, or reject it with a reason.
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

That starts PostgreSQL, pgAdmin, Mailpit and Django's development server in Docker, applies migrations and loads the demo data. Saving a file reloads the server.

- The app: http://localhost:8000
- The database in your browser (pgAdmin, already connected, no login): http://localhost:5050
- Every email the app sends, such as residents' updates (Mailpit, nothing is really delivered): http://localhost:8025

Other options:

| Command | What it does |
| --- | --- |
| `.\run.ps1 -Local` | Dev server on your machine instead (needs uv), database in Docker |
| `.\run.ps1 -Prod` | The published production image, as anyone would run it (`-Build` builds it from this folder) |
| `.\run.ps1 -Ai` | Also run the local AI model for triage (downloads about 3 GB the first time). Combine it with another option, e.g. `.\run.ps1 -Local -Ai` |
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
| `TRIAGE_AI` | No, default off | `api` to check report types with a hosted model, `ollama` for a local one. |
| `TRIAGE_API_KEY` | With `api` | The hosted model's key. |
| `TRIAGE_API_URL` / `TRIAGE_API_MODEL` | No, Gemini / `gemini-3.5-flash-lite` | Any OpenAI-style chat API and a model on it that reads images. |
| `OLLAMA_URL` / `OLLAMA_MODEL` | No, `http://localhost:11434` / `gemma3:4b` | Where Ollama runs and which model it uses. Any Ollama model that reads images works. |
| `ANTHROPIC_API_KEY`, `CLOUDINARY_URL` | No | AI photo check, and photo storage on Cloudinary. |
| `SITE_URL` | No, default `http://localhost:8000` | The site's address, used in the links in residents' emails. |
| `DEFAULT_FROM_EMAIL` | No, default `StreetFix <updates@streetfix.test>` | Who residents' update emails come from. |
| `EMAIL_HOST` | No | An SMTP email service for residents' updates, such as Brevo, Mailjet, Resend or Gmail. Without one, update emails fail and are logged; reports and job updates still go through. |
| `EMAIL_PORT` / `EMAIL_USE_TLS` | No, `587` / `true` | The service's SMTP port, and whether it uses TLS. |
| `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | With most services | The service's SMTP login. |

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

`seed_demo` creates a manager (`maya`), two officers (`priya` and `tom`), six jobs at different stages from not yet triaged to awaiting approval, and nine user reports: one behind each job and three new ones that it then triages. One starts a new job, one joins the street light job nearby, and one has no clear type, so it waits in Maya's Needs a look list. It also gives the demo problem types their triage rules, and triages any report left untriaged (`python manage.py triage_pending`). Sign in at `/auth/login/` with `<name>@streetfix.test` and the demo password in `employees/management/commands/seed_demo.py`. Every run also marks all accounts' email addresses as verified, so run it again after creating users by hand.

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

1. **Intake, the rest.** An AI assistant fills in the same form for people who prefer to chat.
2. **Analytics.** Trends in volumes, response times and outcomes.
3. **Deployment.** Terraform for cloud hosting, monitoring, an email service account for residents' updates (the app can send through any SMTP service; see `EMAIL_HOST`), and a daily run of `forget_old_contacts`. The Docker image and GitHub Actions are done.

## Licence and origin

The workforce code began in the StreetFix group project ([molly-thompson/streetfix](https://github.com/molly-thompson/streetfix)), which is MIT licensed. That copyright notice is kept in [LICENSE](LICENSE). The intake, triage and analytics parts here will be new code, not copies of the group project's versions.
