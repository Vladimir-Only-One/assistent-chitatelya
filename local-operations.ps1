#Requires -Version 7.4
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Backup', 'Verify', 'Restore', 'Diagnose', 'ReconcilePlan', 'ReconcileApply')][string]$Action,
    [string]$Destination,
    [string]$Backup,
    [string]$TargetDatabase,
    [string]$TargetStorage,
    [string]$Owner,
    [string]$ConfirmTarget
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
    { $_ -in 'ReconcilePlan', 'ReconcileApply' } {
        if (-not $Backup -or -not $TargetDatabase -or -not $TargetStorage -or -not $Owner) {
            throw 'Specify -Backup, -TargetDatabase, -TargetStorage and -Owner.'
        }
        $arguments[2] = if ($Action -eq 'ReconcilePlan') { 'reconcile-plan' } else { 'reconcile-apply' }
        $arguments += @('--backup', [IO.Path]::GetFullPath($Backup), '--target-database', $TargetDatabase,
            '--target-storage', [IO.Path]::GetFullPath($TargetStorage), '--owner', $Owner)
        if ($Action -eq 'ReconcileApply') {
            if (-not $ConfirmTarget) { throw 'Specify -ConfirmTarget with the exact target database name.' }
            $arguments += @('--confirm-target', $ConfirmTarget)
        }
    }
}
Push-Location (Join-Path $PSScriptRoot 'backend')
try {
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Local operation failed. See the safe error message above.' }
} finally {
    Pop-Location
}
