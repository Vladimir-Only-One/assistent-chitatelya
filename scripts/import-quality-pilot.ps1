#Requires -Version 7.4
[CmdletBinding()]
param([Parameter(Mandatory)][string]$SourcePath)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'local-runtime.ps1')
$state = Read-LocalRuntime
if (-not $state.databasePort -or -not $state.databaseName -or -not $state.databaseUser) {
    throw 'Start local PostgreSQL first.'
}
$password = $env:READER_POSTGRES_PASSWORD
if (-not $password) { $password = $env:PGPASSWORD }
$passwordFile = Join-Path $RuntimeRoot 'postgres-password.txt'
$nativeDirectory = Join-Path $ProjectRoot '.local/postgres/data-local'
if (-not $password -and $state.dataDirectory -eq $nativeDirectory -and (Test-Path -LiteralPath $passwordFile)) {
    $password = [IO.File]::ReadAllText($passwordFile).TrimEnd("`r", "`n")
}
$encoded = if ($password) { ':' + [uri]::EscapeDataString($password) } else { '' }
$dsn = "postgresql://$($state.databaseUser)${encoded}@127.0.0.1:$($state.databasePort)/$($state.databaseName)"
$python = Join-Path $ProjectRoot 'backend/.venv/Scripts/python.exe'
Push-Location (Join-Path $ProjectRoot 'backend')
try {
    Invoke-WithEnvironment @{ DATABASE_URL = $dsn; AI_EXTERNAL_ENABLED = 'false' } {
        & $python -m app.quality_comparison_import --source $SourcePath
        if ($LASTEXITCODE -ne 0) { throw 'Local import failed. Check the source files and database.' }
    }
} finally {
    Pop-Location
    $password = $null
    $dsn = $null
}
