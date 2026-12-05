#requires -Version 5.1
<#
.SYNOPSIS
  Writes CyberJab role passwords into %APPDATA%\postgresql\pgpass.conf.
.DESCRIPTION
  Prompts once per role with hidden input. Only entries for the CyberJab
  databases and roles are replaced; every other line in pgpass.conf is kept.
  The file is written as UTF-8 without BOM and restricted to the current user.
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

$managed = '^' + '(localhost|127\.0\.0\.1)' + ':' + $Port + ':(' + (($Databases | ForEach-Object { [regex]::Escape($_) }) -join '|') + '):(' + (($Users | ForEach-Object { [regex]::Escape($_) }) -join '|') + '):'

$keep = @()
if (Test-Path $file) {
    $keep = @(Get-Content $file | Where-Object { $_ -notmatch $managed })
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllLines($file, ($keep + $entries), $utf8NoBom)
if (-not $env:USERNAME) { throw 'USERNAME is not set; cannot restrict the pgpass ACL' }
& icacls $file /inheritance:r /grant:r "$($env:USERNAME):F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "icacls failed with exit code $LASTEXITCODE" }
Write-Host "Updated $file with $($entries.Count) entries; $($keep.Count) existing lines kept." -ForegroundColor Green
