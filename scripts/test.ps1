#requires -Version 5.1
<#
.SYNOPSIS
  Runs the CyberJab test suites against the test database.
.DESCRIPTION
  Requires TEST_DATABASE_URL (runtime role) and TEST_DATABASE_URL_MIGRATOR.
  Runs backend tests, frontend unit tests and optionally the Playwright E2E.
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
        foreach ($script in @('scripts/seed.py', 'scripts/import_fixtures.py', 'scripts/recompute_relevance.py')) {
            uv run python $script
            if ($LASTEXITCODE -ne 0) { throw "$script failed with exit code $LASTEXITCODE" }
        }
    }
    uv run pytest
    if ($LASTEXITCODE -ne 0) { throw "Backend tests failed with exit code $LASTEXITCODE" }
} finally { Pop-Location }

Push-Location $frontendDir
try {
    pnpm vitest run
    if ($LASTEXITCODE -ne 0) { throw "Frontend tests failed with exit code $LASTEXITCODE" }
    if ($E2E) {
        pnpm playwright test
        if ($LASTEXITCODE -ne 0) { throw "Playwright failed with exit code $LASTEXITCODE" }
    }
} finally { Pop-Location }

Write-Host 'All requested test suites passed.' -ForegroundColor Green
