#requires -Version 5.1
<#
.SYNOPSIS
  Runs the M1-07 runtime release gate locally: clean DB, Playwright E2E,
  denylist scan and evidence collection.
.DESCRIPTION
  Artifacts are written outside the repository, under
  <handoff-root>\M1-07-artifacts\<run-id> by default. No push, merge or deploy.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = '',
    [string]$RunId = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [string]$ArtifactsRoot = '',
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
if (-not $RepoRoot) {
    $RepoRoot = Split-Path $PSScriptRoot -Parent
}
$repo = (Resolve-Path $RepoRoot).Path
if (-not $ArtifactsRoot) {
    $ArtifactsRoot = Join-Path (Split-Path $repo -Parent) 'M1-07-artifacts'
}
$artifacts = Join-Path $ArtifactsRoot $RunId
New-Item -ItemType Directory -Force -Path $artifacts | Out-Null

if (-not $env:DATABASE_URL) {
    $env:DATABASE_URL = 'postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test'
}
if (-not $env:DATABASE_URL_MIGRATOR) {
    $env:DATABASE_URL_MIGRATOR = 'postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test'
}
$env:M1_RUN_ID = $RunId
$env:M1_ARTIFACTS_DIR = $artifacts
$env:M1_COMMIT_SHA = (& git -C $repo rev-parse HEAD).Trim()

if (-not $env:PLAYWRIGHT_CHANNEL) {
    if (Test-Path 'C:\Program Files\Google\Chrome\Application\chrome.exe') {
        $env:PLAYWRIGHT_CHANNEL = 'chrome'
    } elseif (Test-Path 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe') {
        $env:PLAYWRIGHT_CHANNEL = 'msedge'
    }
}

Write-Host "Run id:    $RunId"
Write-Host "Commit:    $($env:M1_COMMIT_SHA)"
Write-Host "Artifacts: $artifacts"

$exitCode = 0

Write-Host "`n== clean database ==" -ForegroundColor Cyan
node (Join-Path $repo 'scripts\m1-e2e-prepare.mjs')
if ($LASTEXITCODE -ne 0) { throw "database preparation failed with exit code $LASTEXITCODE" }

if (-not $SkipBuild) {
    Write-Host "`n== production frontend build (denylist target) ==" -ForegroundColor Cyan
    pnpm --dir (Join-Path $repo 'apps\analyst-web') build
    if ($LASTEXITCODE -ne 0) { throw "frontend build failed with exit code $LASTEXITCODE" }
}

Write-Host "`n== Playwright E2E ==" -ForegroundColor Cyan
pnpm --dir (Join-Path $repo 'apps\analyst-web') exec playwright test
$playwrightExit = $LASTEXITCODE
if ($playwrightExit -ne 0) { $exitCode = $playwrightExit }

$trace = Get-ChildItem -Path (Join-Path $artifacts 'playwright') -Recurse -Filter trace.zip -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($trace) {
    Copy-Item $trace.FullName (Join-Path $artifacts 'trace.zip') -Force
} else {
    Write-Warning 'No Playwright trace.zip found.'
}

Write-Host "`n== denylist scan (AC-15) ==" -ForegroundColor Cyan
$scanTargets = @(
    (Join-Path $repo 'contracts\analyst\openapi.json'),
    (Join-Path $repo 'apps\analyst-web\dist'),
    (Join-Path $artifacts 'api-json'),
    (Join-Path $artifacts 'backend.out.log'),
    (Join-Path $artifacts 'backend.err.log')
)
node (Join-Path $repo 'scripts\denylist-scan.mjs') --require-all --out (Join-Path $artifacts 'denylist-report.json') @scanTargets
$denylistExit = $LASTEXITCODE
if ($denylistExit -ne 0) { $exitCode = $denylistExit }

Write-Host "`n== result ==" -ForegroundColor Cyan
Write-Host "Playwright exit: $playwrightExit"
Write-Host "Denylist exit:   $denylistExit"
Write-Host "Summary:         $(Join-Path $artifacts 'summary.json')"
Write-Host "Denylist report: $(Join-Path $artifacts 'denylist-report.json')"
exit $exitCode
