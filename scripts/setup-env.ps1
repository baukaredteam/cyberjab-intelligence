#requires -Version 5.1
<#
.SYNOPSIS
  Checks the M1 development environment without installing anything.
.DESCRIPTION
  Prints the versions of node, pnpm, python, uv, git, psql and the state of the
  PostgreSQL service. Exits 1 only when a required tool is missing.
#>
[CmdletBinding()]
param(
    [string]$PgBin = 'C:\Program Files\PostgreSQL\18\bin'
)

$ErrorActionPreference = 'Continue'
$required = @('node', 'pnpm', 'python', 'uv', 'git')
$missing = @()

function Show-Tool([string]$Name) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) {
        Write-Host ("{0,-10} MISSING" -f $Name) -ForegroundColor Red
        return $false
    }
    $version = & $Name --version 2>&1 | Select-Object -First 1
    Write-Host ("{0,-10} {1}  ({2})" -f $Name, $version, $cmd.Source)
    return $true
}

Write-Host '== Toolchain ==' -ForegroundColor Cyan
foreach ($tool in @('node', 'pnpm', 'python', 'uv', 'git')) {
    if (-not (Show-Tool $tool)) { $missing += $tool }
}

$psql = Join-Path $PgBin 'psql.exe'
if (Test-Path $psql) {
    Write-Host ("{0,-10} {1}  ({2})" -f 'psql', (& $psql --version), $psql)
} else {
    Write-Host ("{0,-10} MISSING at {1}" -f 'psql', $psql) -ForegroundColor Yellow
}

foreach ($optional in @('docker', 'make', 'playwright')) {
    $cmd = Get-Command $optional -ErrorAction SilentlyContinue
    if ($cmd) { Write-Host ("{0,-10} {1}" -f $optional, $cmd.Source) }
    else { Write-Host ("{0,-10} not installed (optional in M1)" -f $optional) -ForegroundColor DarkGray }
}

Write-Host ''
Write-Host '== PostgreSQL ==' -ForegroundColor Cyan
$service = Get-Service -Name 'postgresql-x64-18' -ErrorAction SilentlyContinue
if ($service) {
    Write-Host ("service    postgresql-x64-18: {0}" -f $service.Status)
} else {
    Write-Host 'service    postgresql-x64-18 not found' -ForegroundColor Red
}
$listener = Get-NetTCPConnection -LocalPort 5432 -State Listen -ErrorAction SilentlyContinue
if ($listener) { Write-Host 'port 5432  listening' } else { Write-Host 'port 5432  NOT listening' -ForegroundColor Red }

$vector = Get-ChildItem (Join-Path (Split-Path $PgBin -Parent) 'share\extension') -Filter 'vector*' -ErrorAction SilentlyContinue
if ($vector) { Write-Host 'pgvector   installed' } else { Write-Host 'pgvector   not installed (not needed in M1)' -ForegroundColor DarkGray }

if ($missing.Count -gt 0) {
    Write-Host ''
    Write-Host ("Missing required tools: {0}" -f ($missing -join ', ')) -ForegroundColor Red
    exit 1
}
Write-Host ''
Write-Host 'Environment check passed.' -ForegroundColor Green
exit 0
