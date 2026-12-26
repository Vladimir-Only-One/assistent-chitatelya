#Requires -Version 7.4
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Backup', 'Verify', 'Restore', 'Diagnose')][string]$Action,
    [string]$Destination,
    [string]$Backup,
    [string]$TargetDatabase,
    [string]$TargetStorage
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$python = Join-Path $PSScriptRoot 'backend/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The local Python environment is missing. Prepare the application first.'
}
$arguments = @('-m', 'app.local_operations', $Action.ToLowerInvariant())
switch ($Action) {
    'Backup' {
        if (-not $Destination) { throw 'Specify a new -Destination outside the project.' }
        $arguments += @('--destination', [IO.Path]::GetFullPath($Destination))
    }
    'Verify' {
        if (-not $Backup) { throw 'Specify -Backup.' }
        $arguments += @('--backup', [IO.Path]::GetFullPath($Backup))
    }
    'Restore' {
        if (-not $Backup -or -not $TargetDatabase -or -not $TargetStorage) {
            throw 'Specify -Backup, -TargetDatabase and a new -TargetStorage.'
        }
        $arguments += @('--backup', [IO.Path]::GetFullPath($Backup),
            '--target-database', $TargetDatabase, '--target-storage', [IO.Path]::GetFullPath($TargetStorage))
    }
}
Push-Location (Join-Path $PSScriptRoot 'backend')
try {
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Local operation failed. See the safe error message above.' }
} finally {
    Pop-Location
}
