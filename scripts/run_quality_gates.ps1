<#
.SYNOPSIS
    K2 FRS Canonical Local Quality Gates Runner (Gates 1-7).
.DESCRIPTION
    Executes static analysis, contract parity, backend unit/PG16 tests,
    Playwright E2E, Next.js build, Flutter tests/analyzer, and dependency audits.
#>
param(
    [switch]$IncludeBuilds,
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
if ($PostgresUrl) { $env:TEST_POSTGRES_URL = $PostgresUrl }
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

Pop-Location
Write-Host "All selected K2 FRS quality gates passed." -ForegroundColor Green
