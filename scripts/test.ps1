#requires -Version 5.1
<#
.SYNOPSIS
  Runs the CyberJab test suites against the test database.
.DESCRIPTION
  Requires TEST_DATABASE_URL (runtime role) and TEST_DATABASE_URL_MIGRATOR.
  Runs backend tests, frontend unit tests and optionally the Playwright E2E.
  With -DbTests the disposable database is rebuilt from migrations before the
  backend suite, and again before Playwright so the E2E starts from the
  seeded baseline instead of pytest's leftovers.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = (Get-Location).Path,
    [switch]$E2E,
    [switch]$DbTests
)

$ErrorActionPreference = 'Stop'
if ($DbTests -and -not $env:TEST_DATABASE_URL) { throw 'TEST_DATABASE_URL is not set.' }
if ($DbTests -and -not $env:TEST_DATABASE_URL_MIGRATOR) { throw 'TEST_DATABASE_URL_MIGRATOR is not set.' }

$backendDir = Join-Path $RepoRoot 'backend'
$frontendDir = Join-Path $RepoRoot 'apps\analyst-web'

Push-Location $backendDir
try {
    if ($DbTests) {
        $env:DATABASE_URL_MIGRATOR = $env:TEST_DATABASE_URL_MIGRATOR
        $env:DATABASE_URL = $env:TEST_DATABASE_URL
        # A previous E2E run leaves edited profiles and analyses behind; the
        # fixture import only accepts the seeded baseline, so rebuild the
        # disposable database (migrate down/up, seed, fixtures, relevance).
        node (Join-Path $RepoRoot 'scripts\m2-e2e-prepare.mjs')
        if ($LASTEXITCODE -ne 0) { throw "Database preparation failed with exit code $LASTEXITCODE" }
    }
    uv run pytest
    if ($LASTEXITCODE -ne 0) { throw "Backend tests failed with exit code $LASTEXITCODE" }
} finally { Pop-Location }

Push-Location $frontendDir
try {
    pnpm vitest run
    if ($LASTEXITCODE -ne 0) { throw "Frontend tests failed with exit code $LASTEXITCODE" }
    if ($E2E) {
        # pytest approves analyses in the shared test database; the runtime gate
        # needs the seeded baseline, so rebuild the disposable database again.
        node (Join-Path $RepoRoot 'scripts\m2-e2e-prepare.mjs')
        if ($LASTEXITCODE -ne 0) { throw "E2E database preparation failed with exit code $LASTEXITCODE" }
        pnpm playwright test
        if ($LASTEXITCODE -ne 0) { throw "Playwright failed with exit code $LASTEXITCODE" }
    }
} finally { Pop-Location }

Write-Host 'All requested test suites passed.' -ForegroundColor Green
