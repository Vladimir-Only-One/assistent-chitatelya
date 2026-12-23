#Requires -Version 7.4
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'scripts/local-runtime.ps1')

$lock = Lock-LocalRuntime
try {
    $state = Read-LocalRuntime
    $errors = [Collections.Generic.List[string]]::new()
    foreach ($name in $ProcessOrder) {
        try { Stop-ManagedProcess $name $state }
        catch { $errors.Add($_.Exception.Message) }
    }
    if ($errors.Count) { throw ($errors -join ' ') }
    Write-Host 'Reader Assistant is stopped. PostgreSQL data is preserved.'
} finally { $lock.Dispose() }
