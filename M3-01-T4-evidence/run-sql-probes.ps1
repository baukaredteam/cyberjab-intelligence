$ErrorActionPreference = 'Stop'
$psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
$root = Split-Path -Parent $PSScriptRoot
$sql = Join-Path $root 'backend\tests\sql'
$log = Join-Path $root 'M3-01-T4-evidence\sql-probes.log'
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
Remove-Item $log -ErrorAction SilentlyContinue

function Invoke-Sql([string]$user, [string]$file) {
    $path = Join-Path $sql $file
    # Expected negative probes write SQL errors to stderr; PowerShell 5.1 turns
    # native stderr into ErrorRecords. Keep them from aborting the wrapper.
    $ErrorActionPreference = 'Continue'
    $output = & $psql -h localhost -U $user -d cyberjab_test -v ON_ERROR_STOP=1 -f $path 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    $output | Add-Content $log
    "EXIT $code  $user  $file" | Add-Content $log
    if ($code -ne 0) {
        Write-Host "FAILED exit $code $user $file"
        $output | Select-Object -Last 15
        exit $code
    }
    Write-Host "ok   $user  $file"
}

Write-Host '=== 0018 ==='
Invoke-Sql cyberjab_migrator '0018_pointer_ties_seed.sql'
Invoke-Sql cyberjab_app '0018_pointer_ties.sql'
Invoke-Sql cyberjab_migrator '0018_pointer_ties_cleanup.sql'

Write-Host '=== 0019 ==='
Invoke-Sql cyberjab_migrator '0018_pointer_ties_seed.sql'
Invoke-Sql cyberjab_app '0019_insert_ties.sql'
Invoke-Sql cyberjab_migrator '0018_pointer_ties_cleanup.sql'

Write-Host '=== 0020 ==='
Invoke-Sql cyberjab_migrator '0018_pointer_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0026_self_approval_seed.sql'
Invoke-Sql cyberjab_app '0020_residual_ties.sql'
Invoke-Sql cyberjab_migrator '0026_self_approval_cleanup.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_cleanup.sql'
Invoke-Sql cyberjab_migrator '0018_pointer_ties_cleanup.sql'

Write-Host '=== 0021 ==='
Invoke-Sql cyberjab_migrator '0018_pointer_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0021_insert_parent_ties_seed.sql'
Invoke-Sql cyberjab_app '0021_insert_parent_ties.sql'
Invoke-Sql cyberjab_migrator '0021_insert_parent_ties_cleanup.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_cleanup.sql'
Invoke-Sql cyberjab_migrator '0018_pointer_ties_cleanup.sql'

Write-Host '=== 0022 ==='
Invoke-Sql cyberjab_migrator '0018_pointer_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0022_tenant_move_guard_seed.sql'
Invoke-Sql cyberjab_app '0022_tenant_move_guard.sql'
Invoke-Sql cyberjab_migrator '0022_tenant_move_guard_cleanup.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_cleanup.sql'
Invoke-Sql cyberjab_migrator '0018_pointer_ties_cleanup.sql'

Write-Host '=== 0023 ==='
Invoke-Sql cyberjab_migrator '0023_operator_scope_seed.sql'
Invoke-Sql cyberjab_app '0023_operator_scope.sql'
Invoke-Sql cyberjab_migrator '0023_operator_scope_cleanup.sql'

Write-Host '=== 0024 ==='
Invoke-Sql cyberjab_migrator '0024_budget_probe_seed.sql'
Invoke-Sql cyberjab_app '0024_budget_probe.sql'
Invoke-Sql cyberjab_migrator '0024_budget_probe_cleanup.sql'

Write-Host '=== 0025 ==='
Invoke-Sql cyberjab_app '0025_budget_grant_probe.sql'

Write-Host '=== 0026 ==='
Invoke-Sql cyberjab_migrator '0018_pointer_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_seed.sql'
Invoke-Sql cyberjab_migrator '0026_self_approval_seed.sql'
Invoke-Sql cyberjab_app '0026_self_approval_probe.sql'
Invoke-Sql cyberjab_migrator '0026_self_approval_cleanup.sql'
Invoke-Sql cyberjab_migrator '0020_residual_ties_cleanup.sql'
Invoke-Sql cyberjab_migrator '0018_pointer_ties_cleanup.sql'

Write-Host 'ALL SQL PROBES PASSED'
