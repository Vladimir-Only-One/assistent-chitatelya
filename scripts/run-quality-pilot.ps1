#Requires -Version 7.4
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PolicyPath,
    [Parameter(Mandatory)][string]$ApprovalPath,
    [switch]$Confirm
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $Confirm) { throw 'Separate owner approval and -Confirm are required.' }
. (Join-Path $PSScriptRoot 'local-runtime.ps1')
$localRoot = [IO.Path]::GetFullPath((Join-Path $ProjectRoot '.local')) + [IO.Path]::DirectorySeparatorChar
foreach ($path in @($PolicyPath, $ApprovalPath)) {
    $resolved = (Resolve-Path -LiteralPath $path).Path
    if (-not $resolved.StartsWith($localRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Policy and approval must be in the local private directory.'
    }
}
$policy = (Resolve-Path -LiteralPath $PolicyPath).Path
$approval = (Resolve-Path -LiteralPath $ApprovalPath).Path
$state = Read-LocalRuntime
if (-not $state.databasePort -or -not $state.databaseName -or -not $state.databaseUser) {
    throw 'Start the local PostgreSQL instance first.'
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
    Invoke-WithEnvironment @{ DATABASE_URL = $dsn; AI_EXTERNAL_ENABLED = 'true'; AI_POLICY_FILE = $policy } {
        & $python -m app.quality_pilot run --approval $approval --confirm
        if ($LASTEXITCODE -ne 0) { throw 'Pilot stopped. Check local accounting before any further action.' }
    }
} finally {
    Pop-Location
    $password = $null
    $dsn = $null
}
