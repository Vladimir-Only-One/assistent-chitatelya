$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RuntimeRoot = Join-Path $ProjectRoot '.local/runtime'
$LogRoot = Join-Path $RuntimeRoot 'logs'
$StateFile = Join-Path $RuntimeRoot 'processes.json'
$LocalOrigin = 'http://127.0.0.1:8080'
$ProcessOrder = @('frontend', 'worker', 'backend', 'postgres')

function Lock-LocalRuntime {
    [void][IO.Directory]::CreateDirectory($LogRoot)
    try {
        return [IO.File]::Open((Join-Path $RuntimeRoot 'launch.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    } catch [IO.IOException] {
        throw 'Another start.ps1 or stop.ps1 is already running.'
    }
}

function Read-LocalRuntime {
    if (-not (Test-Path -LiteralPath $StateFile -PathType Leaf)) {
        return @{ processes = @{} }
    }
    return Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json -AsHashtable
}

function Save-LocalRuntime([hashtable]$State) {
    $temporary = "$StateFile.tmp"
    [IO.File]::WriteAllText($temporary, ($State | ConvertTo-Json -Depth 6))
    [IO.File]::Move($temporary, $StateFile, $true)
}

function Get-ManagedProcess($Entry) {
    if (-not $Entry) { return }
    $process = Get-Process -Id $Entry.pid -ErrorAction SilentlyContinue
    if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $Entry.started) {
        return $process
    }
}

function Save-ManagedProcess([string]$Name, [System.Diagnostics.Process]$Process, [hashtable]$State) {
    $State.processes[$Name] = @{ pid = $Process.Id; started = $Process.StartTime.ToUniversalTime().Ticks.ToString() }
    Save-LocalRuntime $State
}

function Start-ManagedProcess {
    param([string]$Name, [string]$Program, [string]$Arguments, [string]$Directory,
          [hashtable]$Environment, [hashtable]$State)
    $process = Start-Process -FilePath $Program -ArgumentList $Arguments -WorkingDirectory $Directory `
        -Environment $Environment -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $LogRoot "$Name.out.log") `
        -RedirectStandardError (Join-Path $LogRoot "$Name.err.log")
    Save-ManagedProcess -Name $Name -Process $process -State $State
}

function Stop-ManagedProcess([string]$Name, [hashtable]$State) {
    $process = Get-ManagedProcess $State.processes[$Name]
    if ($process) {
        if ($Name -eq 'postgres') {
            $pidFile = Join-Path $State.dataDirectory 'postmaster.pid'
            if (-not (Test-Path -LiteralPath $pidFile -PathType Leaf) -or
                (Get-Content -LiteralPath $pidFile -TotalCount 1) -ne "$($process.Id)") {
                throw 'The PostgreSQL PID does not match the recorded cluster. No signal was sent.'
            }
            & (Join-Path $State.postgresBin 'pg_ctl.exe') -D $State.dataDirectory -m fast -w -t 20 stop
            if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL shutdown failed.' }
        } else {
            try { $process.Kill($true) }
            catch [InvalidOperationException] { if (-not $process.HasExited) { throw } }
            if (-not $process.WaitForExit(8000)) { throw "$Name did not exit." }
        }
        Write-Host "Stopped $Name."
    }
    $State.processes.Remove($Name)
    Save-LocalRuntime $State
}

function Assert-FreePort([int]$Port) {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    try {
        $listener.ExclusiveAddressUse = $true
        $listener.Start()
    } catch [Net.Sockets.SocketException] {
        throw "Local port $Port is busy. No existing process was stopped."
    } finally { $listener.Stop() }
}

function Wait-LocalReady([scriptblock]$Probe, [string]$Name, [hashtable]$State, [int]$Seconds = 25) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        if (-not (Get-ManagedProcess $State.processes[$Name])) { break }
        if (& $Probe) { return }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$Name did not become ready. See .local/runtime/logs/$Name.err.log."
}

function Invoke-WithEnvironment([hashtable]$Variables, [scriptblock]$Action) {
    $saved = @{}
    try {
        foreach ($name in $Variables.Keys) {
            $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            [Environment]::SetEnvironmentVariable($name, $Variables[$name], 'Process')
        }
        & $Action
    } finally {
        foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process') }
    }
}
