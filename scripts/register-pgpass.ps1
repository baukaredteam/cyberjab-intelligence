#requires -Version 5.1
<#
.SYNOPSIS
  Writes CyberJab role passwords into %APPDATA%\postgresql\pgpass.conf.
.DESCRIPTION
  Prompts once per role with hidden input and writes one line per database.
  Passwords never appear in the console history or in this repository.
#>
[CmdletBinding()]
param(
    [string]$PgHost = 'localhost',
    [int]$Port = 5432,
    [string[]]$Databases = @('cyberjab_dev', 'cyberjab_test'),
    [string[]]$Users = @('cyberjab_app', 'cyberjab_migrator')
)

$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:APPDATA 'postgresql'
$file = Join-Path $dir 'pgpass.conf'
New-Item -ItemType Directory -Force -Path $dir | Out-Null

$entries = New-Object System.Collections.Generic.List[string]
foreach ($user in $Users) {
    $secure = Read-Host -AsSecureString "Password for $user (input hidden)"
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    if ([string]::IsNullOrEmpty($plain)) { throw "Empty password for $user" }
    if ($plain.Contains(':')) { throw "The password for $user contains ':' which pgpass cannot represent" }
    foreach ($db in $Databases) {
        $entries.Add("${PgHost}:${Port}:${db}:${user}:${plain}")
    }
}

$header = @()
if (Test-Path $file) {
    $header = @(Get-Content $file | Where-Object { $_ -match '^\s*#' })
}
$header += '# Written by scripts/register-pgpass.ps1'
Set-Content -Path $file -Value ($header + $entries) -Encoding UTF8
Write-Host "Updated $file with $($entries.Count) entries." -ForegroundColor Green
