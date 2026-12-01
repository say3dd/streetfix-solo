# StreetFix (solo rebuild)

StreetFix is a street-repair app for a council. Residents report problems such as potholes, broken street lights and fly-tipping. Staff triage the reports, send officers out and check the work before a job is closed.

This repository is my solo rebuild. It starts with the workforce side, the part I wrote in the original group project, and will grow to cover the whole app.

## What's here

The language used throughout the code: a resident sends a **user report**, the council works on a **job**, and an officer records each site **visit**.

**Public report form** (`/`, the `user_reports` app)

- Residents choose the problem type, describe it, drop a pin on the map (or use their device location), add up to 3 photos and optionally leave contact details.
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

## Running it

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

GitHub Actions (`.github/workflows/ci.yml`) runs the same checks on every pull request and push to `main`: ruff, mypy and djLint, a check for missing migrations, and pytest with coverage against a PostgreSQL 18 service container.

Settings are split into `base`, `development`, `testing` and `production` under `config/settings/`. Tests use the testing settings, which turn off address lookups, photo uploads and the AI check. Postgres must be running (`docker compose up -d`) before you run them. To start with a fresh database, run `docker compose down -v`.

## Still to rebuild

1. **Intake, the rest.** Residents check their report's progress, and an AI assistant fills in the same form for people who prefer to chat.
2. **Triage.** Staff turn user reports into jobs, set priority and urgency, link duplicates and pass jobs to dispatch.
3. **Analytics.** Trends in volumes, response times and outcomes.
4. **Deployment.** A Docker image, Terraform for cloud hosting, and monitoring. CI on GitHub Actions is done.

## Licence and origin

The workforce code began in the StreetFix group project ([molly-thompson/streetfix](https://github.com/molly-thompson/streetfix)), which is MIT licensed. That copyright notice is kept in [LICENSE](LICENSE). The intake, triage and analytics parts here will be new code, not copies of the group project's versions.
