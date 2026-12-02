<#
.SYNOPSIS
    Start StreetFix in one go.

.DESCRIPTION
    With no options, runs everything in Docker for development: PostgreSQL,
    pgAdmin, and Django's live-reloading server with this folder mounted in. On
    start it applies migrations and loads the demo data, which also marks
    every account's email verified. Only Docker Desktop is needed.

.EXAMPLE
    .\run.ps1              # dev server in Docker on http://localhost:8000
.EXAMPLE
    .\run.ps1 -Local       # dev server on this machine (needs uv), database in Docker
.EXAMPLE
    .\run.ps1 -Prod        # the published production image, as anyone would run it
.EXAMPLE
    .\run.ps1 -Prod -Build # the production image, built from this folder
.EXAMPLE
    .\run.ps1 -Ai          # also run the local AI model that checks report types
.EXAMPLE
    .\run.ps1 -Admin       # create an admin login for /site-admin/
.EXAMPLE
    .\run.ps1 -Sql         # open a SQL prompt on the database
.EXAMPLE
    .\run.ps1 -Pgadmin     # just the database and pgAdmin (http://localhost:5050)
.EXAMPLE
    .\run.ps1 -Stop        # stop everything (data is kept)
#>
param(
    [switch]$Local,
    [switch]$Prod,
    [switch]$Build,
    [switch]$Ai,
    [switch]$Admin,
    [switch]$Sql,
    [switch]$Pgadmin,
    [switch]$Stop
)

# Docker writes progress to stderr, which Windows PowerShell 5.1 would treat as
# an error; each step checks the exit code instead.
$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot
$Url = "http://localhost:8000"
$PgadminUrl = "http://localhost:5050"

function Invoke-Step {
    param([string]$Title, [scriptblock]$Command)
    Write-Host ""
    Write-Host "==> $Title" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Failed: $Title" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

function Assert-Docker {
    docker info *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Docker isn't running. Start Docker Desktop, then try again." -ForegroundColor Red
        exit 1
    }
}

function Initialize-EnvFile {
    if (Test-Path ".env") { return }
    $key = "$([guid]::NewGuid().ToString('N'))$([guid]::NewGuid().ToString('N'))"
    $lines = (Get-Content ".env.example") -replace '^DJANGO_SECRET_KEY=.*$', "DJANGO_SECRET_KEY=`"$key`""
    # Write without a byte-order mark, so Docker Compose reads the first line correctly.
    [System.IO.File]::WriteAllLines("$PSScriptRoot\.env", $lines)
    Write-Host "Created .env with a new secret key." -ForegroundColor Yellow
}

# The dev container, the local server and the production container all use
# port 8000, so only one of them can run at a time.
function Stop-WebServers {
    docker compose --profile app --profile dev stop app dev *> $null
}

function Start-Pgadmin {
    Invoke-Step "Starting pgAdmin" { docker compose --profile tools up -d --wait pgadmin }
}

# Automatic triage checks each report's problem type with a local model in
# Ollama. The first run downloads the model (a few GB) into a Docker volume.
function Start-Ollama {
    $model = if ($env:OLLAMA_MODEL) { $env:OLLAMA_MODEL } else { "gemma3:4b" }
    $env:TRIAGE_AI = "ollama"
    Invoke-Step "Starting Ollama" { docker compose --profile ai up -d ollama }
    Invoke-Step "Getting the $model model (slow the first time)" {
        docker compose --profile ai exec ollama ollama pull $model
    }
}

function Test-DevContainerRunning {
    $running = docker compose --profile dev ps --status running --services 2> $null
    return ($running -contains "dev")
}

if ($Stop) {
    Invoke-Step "Stopping StreetFix and the database (data is kept)" {
        docker compose --profile app --profile dev --profile tools --profile ai stop
    }
    exit 0
}

Assert-Docker
Initialize-EnvFile
if ($Ai) { Start-Ollama }

if ($Sql) {
    Invoke-Step "Starting PostgreSQL" { docker compose up -d --wait db }
    Write-Host "Type \dt to list tables, \q to quit." -ForegroundColor Yellow
    docker compose exec db psql -U streetfix -d streetfix
    exit 0
}

if ($Pgadmin) {
    Start-Pgadmin
    Write-Host ""
    Write-Host "pgAdmin: $PgadminUrl (already connected to the StreetFix database)" -ForegroundColor Green
    exit 0
}

if ($Admin) {
    if ($Local -or -not (Test-DevContainerRunning)) {
        Invoke-Step "Starting PostgreSQL" { docker compose up -d --wait db }
        Invoke-Step "Applying migrations" { uv run python manage.py migrate }
        Invoke-Step "Creating an admin login" { uv run python manage.py createsuperuser }
        Invoke-Step "Verifying emails" { uv run python manage.py seed_demo }
    } else {
        Invoke-Step "Creating an admin login" {
            docker compose --profile dev exec dev python manage.py createsuperuser
        }
        Invoke-Step "Verifying emails" {
            docker compose --profile dev exec dev python manage.py seed_demo
        }
    }
    Write-Host ""
    Write-Host "Admin ready: $Url/site-admin/" -ForegroundColor Green
    exit 0
}

if ($Prod) {
    Stop-WebServers
    $env:DJANGO_SEED_DEMO = "true"
    if ($Build) {
        Invoke-Step "Building the production image and starting it with PostgreSQL" {
            docker compose --profile app up -d --wait --build app
        }
    } else {
        Invoke-Step "Pulling the published image" { docker compose --profile app pull app }
        Invoke-Step "Starting it with PostgreSQL" {
            docker compose --profile app up -d --wait --no-build app
        }
    }
    Write-Host ""
    Write-Host "StreetFix (production image): $Url" -ForegroundColor Green
    Write-Host "Logs: docker compose --profile app logs -f app    Stop: .\run.ps1 -Stop"
    exit 0
}

if ($Local) {
    Stop-WebServers
    Invoke-Step "Starting PostgreSQL" { docker compose up -d --wait db }
    Invoke-Step "Installing dependencies" { uv sync }
    Invoke-Step "Applying migrations" { uv run python manage.py migrate }
    Invoke-Step "Loading demo data and verifying emails" { uv run python manage.py seed_demo }
    Start-Pgadmin
    Write-Host ""
    Write-Host "StreetFix: $Url    Admin: $Url/site-admin/    pgAdmin: $PgadminUrl" -ForegroundColor Green
    Write-Host "Press Ctrl+C to stop the server. The database keeps running (.\run.ps1 -Stop)."
    uv run python manage.py runserver 8000
    exit $LASTEXITCODE
}

# Default: the development server in Docker.
Stop-WebServers
Invoke-Step "Building the dev image and starting it with PostgreSQL" {
    docker compose --profile dev up -d --build --wait dev
}
Start-Pgadmin
Write-Host ""
Write-Host "StreetFix: $Url    Admin: $Url/site-admin/    pgAdmin: $PgadminUrl" -ForegroundColor Green
Write-Host "Saving a file reloads the server. Showing logs; Ctrl+C stops the logs, not the app."
Write-Host "Stop everything with .\run.ps1 -Stop"
docker compose --profile dev logs -f dev
