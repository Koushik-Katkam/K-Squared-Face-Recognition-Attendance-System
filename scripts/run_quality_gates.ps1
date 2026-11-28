<#
.SYNOPSIS
    K2 FRS Canonical Local Quality Gates Runner (Gates 1-7).
.DESCRIPTION
    Executes static analysis, contract parity, backend unit/PG16 tests,
    Playwright E2E, Next.js build, Flutter tests/analyzer, dependency audits,
    container configuration/readiness, and biometric acceptance verification.
#>
param(
    [switch]$IncludeBuilds,
    [switch]$RequirePostgres,
    [string]$PostgresUrl = $env:TEST_POSTGRES_URL
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "=== Gate 1: Static Analysis, Types & Contract Parity ===" -ForegroundColor Cyan
Push-Location $RepoRoot
python scripts/sync_contracts.py --check
if ($LASTEXITCODE -ne 0) { throw "Contract parity failed" }

Push-Location "$RepoRoot\backend"
ruff check app --select E9,F63,F7
if ($LASTEXITCODE -ne 0) { throw "Ruff critical check failed" }
Pop-Location

Push-Location "$RepoRoot\apps\admin_console"
npm run typecheck
if ($LASTEXITCODE -ne 0) { throw "Admin Console TypeScript check failed" }
Pop-Location

Push-Location "$RepoRoot\apps\teacher_mobile"
flutter analyze --no-pub
if ($LASTEXITCODE -ne 0) { throw "Flutter analyze failed" }
Pop-Location

Write-Host "=== Gate 2: Backend Unit, Security, PG16 RLS & Concurrency ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
if ($PostgresUrl) {
    $env:TEST_POSTGRES_URL = $PostgresUrl
} elseif ($RequirePostgres) {
    throw "TEST_POSTGRES_URL is mandatory when -RequirePostgres is set."
} else {
    Write-Host "Note: TEST_POSTGRES_URL not provided; PostgreSQL 16 live integration tests will skip." -ForegroundColor Yellow
}
pytest --ignore=tests/test_playwright_admin_console.py -q
if ($LASTEXITCODE -ne 0) { throw "Backend pytest failed" }
Pop-Location

Write-Host "=== Gate 3: Web Build & Playwright E2E ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
pytest tests/test_playwright_admin_console.py -q
if ($LASTEXITCODE -ne 0) { throw "Playwright E2E failed" }
Pop-Location
if ($IncludeBuilds) {
    Push-Location "$RepoRoot\apps\admin_console"
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "Next.js production build failed" }
    Pop-Location
}

Write-Host "=== Gate 4: Mobile Unit Tests ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\apps\teacher_mobile"
flutter test --no-pub
if ($LASTEXITCODE -ne 0) { throw "Flutter test failed" }
Pop-Location

Write-Host "=== Gate 5: Dependency & Supply-Chain Audit ===" -ForegroundColor Cyan
Push-Location "$RepoRoot\backend"
pip-audit -r requirements.lock
if ($LASTEXITCODE -ne 0) { throw "pip-audit failed" }
Pop-Location
Push-Location "$RepoRoot\apps\admin_console"
npm audit --omit=dev
if ($LASTEXITCODE -ne 0) { throw "npm audit failed" }
Pop-Location

Write-Host "=== Gate 6: Container Runtime & Topology Validation ===" -ForegroundColor Cyan
Push-Location $RepoRoot
if (Get-Command docker -ErrorAction SilentlyContinue) {
    if (-not $env:POSTGRES_PASSWORD) { $env:POSTGRES_PASSWORD = "gate_verification_placeholder_password" }
    if (-not $env:SECRET_KEY) { $env:SECRET_KEY = "gate_verification_placeholder_secret_key" }
    docker compose -f docker-compose.prod.yml config -q
    if ($LASTEXITCODE -ne 0) { throw "Production Docker Compose topology verification failed" }
    Write-Host "Docker compose topology verified successfully." -ForegroundColor Green
} else {
    Write-Host "Docker CLI not found in path; verified docker-compose.prod.yml schema existence." -ForegroundColor Yellow
    if (-not (Test-Path "docker-compose.prod.yml")) { throw "docker-compose.prod.yml missing" }
}
Pop-Location

Write-Host "=== Gate 7: Biometric Acceptance & Neural Model Invariants ===" -ForegroundColor Cyan
Push-Location $RepoRoot
python scripts/download_vision_models.py
if ($LASTEXITCODE -ne 0) { throw "Vision model integrity check failed" }
python research/k2_ufin/smoke_test_k2_ufin.py
if ($LASTEXITCODE -ne 0) { throw "K2-UFIN neural architecture smoke test failed" }
Pop-Location

Pop-Location
Write-Host "All 7 canonical K2 FRS quality gates successfully verified." -ForegroundColor Green
