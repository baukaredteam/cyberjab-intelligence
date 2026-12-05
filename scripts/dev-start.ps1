#requires -Version 5.1
<#
.SYNOPSIS
  Starts the CyberJab backend and analyst frontend for local development.
.DESCRIPTION
  Requires the M1 scaffold (backend\ and apps\analyst-web\) and a DATABASE_URL
  in the environment. Writes PID files under .run\ and waits for the backend
  /health endpoint before reporting success. No secrets are stored.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = (Get-Location).Path,
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [int]$HealthTimeoutSeconds = 60
)

$ErrorActionPreference = 'Stop'
$runDir = Join-Path $RepoRoot '.run'
$backendDir = Join-Path $RepoRoot 'backend'
$frontendDir = Join-Path $RepoRoot 'apps\analyst-web'

if (-not (Test-Path (Join-Path $backendDir 'app\main.py'))) {
    throw "Backend scaffold not found at $backendDir. Create the M1-01 scaffold first."
}
if (-not (Test-Path (Join-Path $frontendDir 'package.json'))) {
    throw "Frontend scaffold not found at $frontendDir. Create the M1-01 scaffold first."
}
if (-not $env:APP_ENV) { $env:APP_ENV = 'development' }
if (-not $env:AUTH_MODE) { $env:AUTH_MODE = 'mock' }
if (-not $env:ENABLE_DEV_IDENTITY) { $env:ENABLE_DEV_IDENTITY = '1' }
if (-not $env:DATABASE_URL) {
    Write-Warning 'DATABASE_URL is not set: DB-backed endpoints will fail until the database is provisioned.'
}

New-Item -ItemType Directory -Force -Path $runDir | Out-Null

function Stop-FromPidFile([string]$Name) {
    $file = Join-Path $runDir "$Name.pid"
    if (Test-Path $file) {
        $oldPid = Get-Content $file
        Stop-Process -Id $oldPid -Force -ErrorAction SilentlyContinue
        Remove-Item $file -Force
    }
}
Stop-FromPidFile 'backend'
Stop-FromPidFile 'frontend'

$backendOut = Join-Path $runDir 'backend.out.log'
$backendErr = Join-Path $runDir 'backend.err.log'
$backend = Start-Process -FilePath 'uv' `
    -ArgumentList @('run', 'uvicorn', 'app.main:create_app', '--factory', '--host', '127.0.0.1', '--port', "$BackendPort") `
    -WorkingDirectory $backendDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $backendOut -RedirectStandardError $backendErr
$backend.Id | Set-Content (Join-Path $runDir 'backend.pid')

$frontendOut = Join-Path $runDir 'frontend.out.log'
$frontendErr = Join-Path $runDir 'frontend.err.log'
$frontend = Start-Process -FilePath 'pnpm.cmd' `
    -ArgumentList @('--dir', $frontendDir, 'dev', '--port', "$FrontendPort", '--host', '127.0.0.1') `
    -WorkingDirectory $RepoRoot -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $frontendOut -RedirectStandardError $frontendErr
$frontend.Id | Set-Content (Join-Path $runDir 'frontend.pid')

Write-Host "Backend PID $($backend.Id), frontend PID $($frontend.Id). Waiting for /health ..."
$deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds)
$healthy = $false
while ((Get-Date) -lt $deadline) {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/health" -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200) { $healthy = $true; break }
    } catch { Start-Sleep -Seconds 1 }
}

if (-not $healthy) {
    Write-Host 'Backend did not become healthy. Logs:' -ForegroundColor Red
    Get-Content $backendErr -Tail 40 -ErrorAction SilentlyContinue
    & (Join-Path $PSScriptRoot 'dev-stop.ps1') -RepoRoot $RepoRoot
    throw 'Startup failed: /health did not return 200.'
}

Write-Host "Backend healthy: http://127.0.0.1:$BackendPort" -ForegroundColor Green
if ($env:DATABASE_URL) {
    try {
        $ready = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/ready" -UseBasicParsing -TimeoutSec 5
        if ($ready.StatusCode -ne 200) { throw "ready returned $($ready.StatusCode)" }
        Write-Host "Database ready (runtime role verified)." -ForegroundColor Green
    } catch {
        Write-Host "Backend is up but /ready failed: $($_.Exception.Message)" -ForegroundColor Red
        Get-Content $backendErr -Tail 40 -ErrorAction SilentlyContinue
        & (Join-Path $PSScriptRoot 'dev-stop.ps1') -RepoRoot $RepoRoot
        throw 'Startup failed: database readiness check did not pass.'
    }
} else {
    Write-Warning 'DATABASE_URL is not set: /ready is not checked and DB-backed endpoints will fail.'
}
Write-Host "Frontend:        http://127.0.0.1:$FrontendPort" -ForegroundColor Green
