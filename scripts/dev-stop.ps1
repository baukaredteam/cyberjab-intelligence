#requires -Version 5.1
<#
.SYNOPSIS
  Stops the CyberJab backend and frontend started by dev-start.ps1.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = (Get-Location).Path
)

$ErrorActionPreference = 'Continue'
$runDir = Join-Path $RepoRoot '.run'

foreach ($name in @('frontend', 'backend')) {
    $file = Join-Path $runDir "$name.pid"
    if (-not (Test-Path $file)) {
        Write-Host "$name : no PID file"
        continue
    }
    $processId = Get-Content $file
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
    if ($process) {
        & taskkill /PID $processId /T /F | Out-Null
        Write-Host "$name : stopped PID $processId"
    } else {
        Write-Host "$name : PID $processId was not running"
    }
    Remove-Item $file -Force
}
