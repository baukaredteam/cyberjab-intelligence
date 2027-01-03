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

# Windows PowerShell 5.1 turns a native command's stderr into an error record.
# With ErrorActionPreference=Stop that ends the gate before $LASTEXITCODE is
# checked (alembic prints INFO on stderr). Native tools run with Continue; every
# call site still checks the command's own exit code explicitly.
function Invoke-Native {
    param(
        [Parameter(Mandatory)] [string] $Command,
        [Parameter(ValueFromRemainingArguments)] [string[]] $Arguments
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Command @Arguments
    } finally {
        $ErrorActionPreference = $previous
    }
}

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
        $env:EXPECTED_HEAD = '0051'
        Invoke-Native -Command node -Arguments @(Join-Path $RepoRoot 'scripts\m3-e2e-prepare.mjs')
        if ($LASTEXITCODE -ne 0) { throw "Database preparation failed with exit code $LASTEXITCODE" }

        # The M4/M5/M6/M7/M8/M9/M10/M11/M12/M13 SQL probes are part of the gate, not an
        # optional extra: they prove the 0027-0051 storage boundaries that
        # pytest exercises through the service layer. Each probe raises and
        # exits 3 on failure.
        $psql = (Get-Command psql -ErrorAction SilentlyContinue).Source
        if (-not $psql) {
            $candidate = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending | Select-Object -First 1
            if ($candidate) { $psql = $candidate.FullName }
        }
        if (-not $psql) { throw 'psql was not found; the 0027-0048 SQL probes cannot run.' }

        $migratorUrl = $env:TEST_DATABASE_URL_MIGRATOR -replace 'postgresql\+psycopg://', 'postgresql://'
        $appUrl = $env:TEST_DATABASE_URL -replace 'postgresql\+psycopg://', 'postgresql://'
        $sqlDir = Join-Path $backendDir 'tests\sql'

        $sqlSteps = @(
            @{ Url = $migratorUrl; File = '0027_assessment_schema_seed.sql' },
            @{ Url = $appUrl; File = '0027_assessment_schema_probe.sql' },
            @{ Url = $migratorUrl; File = '0027_assessment_schema_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0027_assessment_schema_seed.sql' },
            @{ Url = $appUrl; File = '0027_review_policy_probe.sql' },
            @{ Url = $migratorUrl; File = '0027_assessment_schema_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0028_hypothesis_validation_seed.sql' },
            @{ Url = $appUrl; File = '0028_hypothesis_validation_probe.sql' },
            @{ Url = $migratorUrl; File = '0028_hypothesis_validation_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0029_budget_reset_seed.sql' },
            @{ Url = $appUrl; File = '0029_budget_reset_probe.sql' },
            @{ Url = $migratorUrl; File = '0029_budget_reset_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0030_approved_export_seed.sql' },
            @{ Url = $appUrl; File = '0030_approved_export_probe.sql' },
            @{ Url = $migratorUrl; File = '0030_approved_export_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0031_delivery_seed.sql' },
            @{ Url = $appUrl; File = '0031_delivery_probe.sql' },
            @{ Url = $migratorUrl; File = '0031_delivery_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0032_fts_seed.sql' },
            @{ Url = $appUrl; File = '0032_fts_probe.sql' },
            @{ Url = $migratorUrl; File = '0032_fts_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0033_memory_seed.sql' },
            @{ Url = $appUrl; File = '0033_memory_probe.sql' },
            @{ Url = $migratorUrl; File = '0033_memory_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0034_environment_seed.sql' },
            @{ Url = $appUrl; File = '0034_environment_probe.sql' },
            @{ Url = $migratorUrl; File = '0034_environment_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0035_feed_seed.sql' },
            @{ Url = $appUrl; File = '0035_feed_probe.sql' },
            @{ Url = $migratorUrl; File = '0035_feed_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0036_onboarding_seed.sql' },
            @{ Url = $appUrl; File = '0036_onboarding_probe.sql' },
            @{ Url = $migratorUrl; File = '0036_onboarding_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0037_agent_seed.sql' },
            @{ Url = $appUrl; File = '0037_agent_probe.sql' },
            @{ Url = $migratorUrl; File = '0037_agent_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0040_egress_seed.sql' },
            @{ Url = $appUrl; File = '0040_egress_probe.sql' },
            @{ Url = $migratorUrl; File = '0040_egress_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0041_link_seed.sql' },
            @{ Url = $appUrl; File = '0041_link_probe.sql' },
            @{ Url = $migratorUrl; File = '0041_link_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0042_tenant_report_seed.sql' },
            @{ Url = $appUrl; File = '0042_tenant_report_probe.sql' },
            @{ Url = $migratorUrl; File = '0042_tenant_report_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0043_agent_control_seed.sql' },
            @{ Url = $appUrl; File = '0043_agent_control_probe.sql' },
            @{ Url = $migratorUrl; File = '0043_agent_control_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0044_hunt_seed.sql' },
            @{ Url = $appUrl; File = '0044_hunt_probe.sql' },
            @{ Url = $migratorUrl; File = '0044_hunt_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0045_harness_seed.sql' },
            @{ Url = $appUrl; File = '0045_harness_probe.sql' },
            @{ Url = $migratorUrl; File = '0045_harness_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0046_hunt_report_seed.sql' },
            @{ Url = $appUrl; File = '0046_hunt_report_probe.sql' },
            @{ Url = $migratorUrl; File = '0046_hunt_report_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0047_copilot_seed.sql' },
            @{ Url = $appUrl; File = '0047_copilot_probe.sql' },
            @{ Url = $migratorUrl; File = '0047_copilot_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0048_intel_notification_seed.sql' },
            @{ Url = $appUrl; File = '0048_intel_notification_probe.sql' },
            @{ Url = $migratorUrl; File = '0048_intel_notification_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0049_multiagent_seed.sql' },
            @{ Url = $appUrl; File = '0049_multiagent_probe.sql' },
            @{ Url = $migratorUrl; File = '0049_multiagent_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0050_sync_seed.sql' },
            @{ Url = $appUrl; File = '0050_sync_probe.sql' },
            @{ Url = $migratorUrl; File = '0050_sync_cleanup.sql' },
            @{ Url = $migratorUrl; File = '0051_retention_seed.sql' },
            @{ Url = $appUrl; File = '0051_retention_probe.sql' },
            @{ Url = $migratorUrl; File = '0051_retention_cleanup.sql' }
        )
        foreach ($step in $sqlSteps) {
            Invoke-Native -Command $psql -Arguments @($step.Url, '-v', 'ON_ERROR_STOP=1', '-f', (Join-Path $sqlDir $step.File))
            if ($LASTEXITCODE -ne 0) {
                throw "SQL probe $($step.File) failed with exit code $LASTEXITCODE"
            }
        }
    }
    Invoke-Native -Command uv -Arguments @('run', 'pytest')
    if ($LASTEXITCODE -ne 0) { throw "Backend tests failed with exit code $LASTEXITCODE" }
} finally { Pop-Location }

Push-Location $frontendDir
try {
    Invoke-Native -Command pnpm -Arguments @('vitest', 'run')
    if ($LASTEXITCODE -ne 0) { throw "Frontend tests failed with exit code $LASTEXITCODE" }
    if ($E2E) {
        # pytest approves analyses in the shared test database; the runtime gate
        # needs the seeded baseline, so rebuild the disposable database again.
        $env:EXPECTED_HEAD = '0051'
        Invoke-Native -Command node -Arguments @(Join-Path $RepoRoot 'scripts\m3-e2e-prepare.mjs')
        if ($LASTEXITCODE -ne 0) { throw "E2E database preparation failed with exit code $LASTEXITCODE" }
        Invoke-Native -Command pnpm -Arguments @('playwright', 'test')
        if ($LASTEXITCODE -ne 0) { throw "Playwright failed with exit code $LASTEXITCODE" }
    }
} finally { Pop-Location }

Write-Host 'All requested test suites passed.' -ForegroundColor Green
