#requires -Version 5.1
<#
.SYNOPSIS
  Provisions the CyberJab dev/test databases and unprivileged roles.
.DESCRIPTION
  Runs db\roles-and-databases.sql as a PostgreSQL administrator. The admin
  password and the two new role passwords are entered interactively by psql;
  this script never stores, echoes or passes them on the command line.
#>
[CmdletBinding()]
param(
    [string]$PgBin = 'C:\Program Files\PostgreSQL\18\bin',
    [string]$DbHost = 'localhost',
    [int]$Port = 5432,
    [string]$AdminUser = 'postgres'
)

$ErrorActionPreference = 'Stop'
$psql = Join-Path $PgBin 'psql.exe'
$sql = Join-Path (Split-Path $PSScriptRoot -Parent) 'db\roles-and-databases.sql'

if (-not (Test-Path $psql)) { throw "psql not found at $psql" }
if (-not (Test-Path $sql)) { throw "SQL file not found at $sql" }

Write-Host 'Provisioning cyberjab_dev / cyberjab_test and roles cyberjab_migrator / cyberjab_app.' -ForegroundColor Cyan
Write-Host 'You will be asked for the admin password, then for the two new role passwords (input hidden).'

& $psql -h $DbHost -p $Port -U $AdminUser -v ON_ERROR_STOP=1 -f $sql
if ($LASTEXITCODE -ne 0) { throw "psql exited with code $LASTEXITCODE" }

Write-Host 'Provisioning finished. Add the role passwords to %APPDATA%\postgresql\pgpass.conf.' -ForegroundColor Green
