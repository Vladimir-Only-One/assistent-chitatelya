#Requires -Version 7.4
[CmdletBinding()]
param(
    [string]$PostgresBin,
    [string]$DataDirectory,
    [ValidateRange(1024, 65535)][int]$DatabasePort = 55439,
    [ValidatePattern('^[a-z][a-z0-9_]{0,62}$')][string]$DatabaseName,
    [ValidatePattern('^[a-z][a-z0-9_]{0,62}$')][string]$DatabaseUser = 'reader'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot 'scripts/local-runtime.ps1')

$lock = Lock-LocalRuntime
$started = [Collections.Generic.List[string]]::new()
try {
    $state = Read-LocalRuntime
    $nativeDirectory = Join-Path $ProjectRoot '.local/postgres/data-local'
    $verifiedDirectory = Join-Path $ProjectRoot '.local/postgres/data'
    if (-not $DataDirectory) {
        $DataDirectory = if (Test-Path -LiteralPath (Join-Path $nativeDirectory 'PG_VERSION')) {
            $nativeDirectory
        } elseif (Test-Path -LiteralPath (Join-Path $verifiedDirectory 'PG_VERSION')) {
            $verifiedDirectory
        } else { $nativeDirectory }
    }
    $DataDirectory = [IO.Path]::GetFullPath($DataDirectory)
    if (-not $DatabaseName) { $DatabaseName = if ($DataDirectory -eq $verifiedDirectory) { 'reader_demo' } else { 'reader' } }
    if (-not $PostgresBin) {
        $portable = Join-Path $ProjectRoot '.local/postgres/pgsql/bin'
        if (Test-Path -LiteralPath (Join-Path $portable 'postgres.exe')) { $PostgresBin = $portable }
        else {
            $postgres = Get-Command postgres.exe -ErrorAction SilentlyContinue
            if ($postgres) { $PostgresBin = Split-Path -Parent $postgres.Source }
        }
    }
    if (-not $PostgresBin) { throw 'Point -PostgresBin to the bin folder of a portable PostgreSQL 17 distribution.' }
    $PostgresBin = (Resolve-Path -LiteralPath $PostgresBin).Path
    foreach ($tool in @('postgres', 'initdb', 'pg_isready', 'pg_ctl', 'psql', 'createdb')) {
        if (-not (Test-Path -LiteralPath (Join-Path $PostgresBin "$tool.exe") -PathType Leaf)) {
            throw "Portable PostgreSQL is missing $tool.exe."
        }
    }

    $active = @($ProcessOrder | Where-Object { Get-ManagedProcess $state.processes[$_] })
    if ($active.Count -and ($state.dataDirectory -ne $DataDirectory -or $state.postgresBin -ne $PostgresBin -or
        $state.databasePort -ne $DatabasePort -or $state.databaseName -ne $DatabaseName -or $state.databaseUser -ne $DatabaseUser)) {
        throw 'The application is running with different local parameters. Run stop.ps1 before changing them.'
    }
    foreach ($entry in @(@{ name = 'postgres'; port = $DatabasePort }, @{ name = 'backend'; port = 8000 }, @{ name = 'frontend'; port = 8080 })) {
        if ($entry.name -notin $active) { Assert-FreePort $entry.port }
    }
    $state.dataDirectory = $DataDirectory
    $state.postgresBin = $PostgresBin
    $state.databasePort = $DatabasePort
    $state.databaseName = $DatabaseName
    $state.databaseUser = $DatabaseUser

    $uv = (Get-Command uv -ErrorAction Stop).Source
    $npm = (Get-Command npm.cmd -ErrorAction Stop).Source
    $node = (Get-Command node.exe -ErrorAction Stop).Source
    $backend = Join-Path $ProjectRoot 'backend'
    $frontend = Join-Path $ProjectRoot 'frontend'
    $python = Join-Path $backend '.venv/Scripts/python.exe'
    $dotenv = Join-Path $ProjectRoot '.env'
    $privateEnvironment = @{ OPENAI_API_KEY = $null; OPENAI_MODEL = $null; DATABASE_URL = $null;
                             PGPASSWORD = $null; READER_POSTGRES_PASSWORD = $null }
    $syncEnvironment = $privateEnvironment.Clone()
    if (-not $env:UV_CACHE_DIR) { $syncEnvironment.UV_CACHE_DIR = Join-Path $ProjectRoot '.local/uv-cache' }
    if (-not $env:npm_config_cache) { $syncEnvironment.npm_config_cache = Join-Path $ProjectRoot '.local/npm-cache' }

    if ('backend' -notin $active -and 'worker' -notin $active) {
        Invoke-WithEnvironment $syncEnvironment {
            & $uv sync --project $backend --locked --python 3.12
            if ($LASTEXITCODE -ne 0) { throw 'Python dependency setup failed.' }
        }
    }
    if ('frontend' -notin $active) {
        Push-Location $frontend
        try {
            Invoke-WithEnvironment $syncEnvironment {
                $manifestHash = (Get-FileHash -LiteralPath 'package-lock.json' -Algorithm SHA256).Hash
                $stamp = Join-Path 'node_modules' '.reader-lock-sha256'
                if (-not (Test-Path -LiteralPath $stamp) -or (Get-Content -LiteralPath $stamp -Raw) -ne $manifestHash) {
                    & $npm ci --no-audit --no-fund
                    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency setup failed.' }
                    [IO.File]::WriteAllText((Join-Path $frontend $stamp), $manifestHash)
                }
                & $npm run build
                if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
            }
        } finally { Pop-Location }
    }

    $password = $env:READER_POSTGRES_PASSWORD
    $passwordFile = Join-Path $RuntimeRoot 'postgres-password.txt'
    if (-not $password -and $DataDirectory -eq $nativeDirectory -and (Test-Path -LiteralPath $passwordFile)) {
        $password = [IO.File]::ReadAllText($passwordFile).TrimEnd("`r", "`n")
    }
    if (-not $password) { $password = $env:PGPASSWORD }
    if (-not (Test-Path -LiteralPath (Join-Path $DataDirectory 'PG_VERSION'))) {
        if ($DataDirectory -ne $nativeDirectory) { throw 'The specified PostgreSQL data directory is not initialized.' }
        if (-not $password) {
            $password = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLowerInvariant()
        }
        if (-not (Test-Path -LiteralPath $passwordFile)) {
            [IO.File]::WriteAllText($passwordFile, "$password`n")
        } elseif ([IO.File]::ReadAllText($passwordFile).TrimEnd("`r", "`n") -ne $password) {
            throw 'The password for this pending initialization differs. Use the existing local password.'
        }
        & (Join-Path $PostgresBin 'initdb.exe') -D $DataDirectory -U $DatabaseUser -A scram-sha-256 `
            "--pwfile=$passwordFile" --encoding=UTF8 --locale=C *> (Join-Path $LogRoot 'postgres-init.log')
        if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL initialization failed. See .local/runtime/logs/postgres-init.log.' }
    }

    if ('postgres' -notin $active) {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            # On Windows pg_ctl creates a restricted token for the PostgreSQL server.
            $pidFile = Join-Path $DataDirectory 'postmaster.pid'
            $launchTime = [DateTime]::UtcNow
            $postgresLog = Join-Path $LogRoot 'postgres.err.log'
            $arguments = '-D "{0}" -l "{1}" -o "-h 127.0.0.1 -p {2}" -w -t 25 start' -f $DataDirectory.TrimEnd('\'), $postgresLog, $DatabasePort
            $controller = Start-Process -FilePath (Join-Path $PostgresBin 'pg_ctl.exe') -ArgumentList $arguments `
                -Environment $privateEnvironment -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput (Join-Path $LogRoot 'pg-ctl.out.log') `
                -RedirectStandardError (Join-Path $LogRoot 'pg-ctl.err.log')
            $controllerExited = $controller.WaitForExit(30000)
            if (Test-Path -LiteralPath $pidFile -PathType Leaf) {
                $postmasterId = [int](Get-Content -LiteralPath $pidFile -TotalCount 1)
                $server = Get-Process -Id $postmasterId -ErrorAction SilentlyContinue
                if ($server -and $server.ProcessName -eq 'postgres' -and $server.StartTime.ToUniversalTime() -ge $launchTime) {
                    Save-ManagedProcess -Name postgres -Process $server -State $state
                    $started.Add('postgres')
                }
            }
            if (-not $controllerExited -or $controller.ExitCode -ne 0 -or 'postgres' -notin $started) {
                throw 'Не удалось запустить PostgreSQL через pg_ctl. См. .local/runtime/logs/postgres.err.log.'
            }
        } else {
            Start-ManagedProcess -Name postgres -Program (Join-Path $PostgresBin 'postgres.exe') `
                -Arguments "-D . -h 127.0.0.1 -p $DatabasePort" -Directory $DataDirectory -Environment $privateEnvironment -State $state
            $started.Add('postgres')
        }
    }
    Wait-LocalReady -Name postgres -State $state -Probe {
        & (Join-Path $PostgresBin 'pg_isready.exe') -h 127.0.0.1 -p $DatabasePort -q 2>$null
        return $LASTEXITCODE -eq 0
    }

    $encoding = if ($password) { ':' + [uri]::EscapeDataString($password) } else { '' }
    $dsn = "postgresql://${DatabaseUser}${encoding}@127.0.0.1:$DatabasePort/$DatabaseName"
    if ('backend' -notin $active -and 'worker' -notin $active) {
        Invoke-WithEnvironment @{ PGPASSWORD = $password; PGCONNECT_TIMEOUT = '3' } {
            $present = & (Join-Path $PostgresBin 'psql.exe') -X -w -h 127.0.0.1 -p $DatabasePort -U $DatabaseUser -d postgres `
                -At -c "SELECT 1 FROM pg_database WHERE datname = '$DatabaseName'" 2> (Join-Path $LogRoot 'postgres-connect.err.log')
            if ($LASTEXITCODE -ne 0) { throw 'Database login failed. For an existing cluster, set READER_POSTGRES_PASSWORD locally.' }
            if ($present -ne '1') {
                & (Join-Path $PostgresBin 'createdb.exe') -w -h 127.0.0.1 -p $DatabasePort -U $DatabaseUser $DatabaseName
                if ($LASTEXITCODE -ne 0) { throw 'Could not create the local application database.' }
            }
        }
        Push-Location $backend
        try {
            Invoke-WithEnvironment @{ DATABASE_URL = $dsn; ACCESS_MODE = 'local' } {
                & $python -m app.migrate
                if ($LASTEXITCODE -ne 0) { throw 'Database migration failed.' }
            }
        } finally { Pop-Location }
    }

    $serverEnvironment = $privateEnvironment.Clone()
    $serverEnvironment.DATABASE_URL = $dsn
    $serverEnvironment.APP_ORIGIN = $LocalOrigin
    $serverEnvironment.ACCESS_MODE = 'local'
    if ('backend' -notin $active) {
        $apiArguments = '-m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log'
        if (Test-Path -LiteralPath $dotenv) { $apiArguments += ' --env-file ../.env' }
        Start-ManagedProcess -Name backend -Program $python -Arguments $apiArguments `
            -Directory $backend -Environment $serverEnvironment -State $state
        $started.Add('backend')
    }
    $readinessHeaders = @{ Host = '127.0.0.1:8080' }
    Wait-LocalReady -Name backend -State $state -Probe {
        try { return (Invoke-RestMethod 'http://127.0.0.1:8000/api/ready' -Headers $readinessHeaders -TimeoutSec 3).ready }
        catch { return $false }
    }

    if ('worker' -notin $active) {
        $workerEnvironment = $serverEnvironment.Clone()
        if ($env:OPENAI_API_KEY) { $workerEnvironment.OPENAI_API_KEY = $env:OPENAI_API_KEY }
        if (Test-Path -LiteralPath $dotenv) {
            $jobSettings = @('JOB_LEASE_SECONDS', 'WORKER_POLL_SECONDS', 'WORKER_STALE_SECONDS', 'DEMO_STEP_SECONDS', 'BOOK_STORAGE_DIR', 'BOOK_MAX_BYTES', 'PRIVACY_JOURNAL_DIR',
                'WORK_PROVIDER', 'WORK_OPENAI_APPROVED', 'WORK_ANALYSIS_MODEL', 'WORK_EMBEDDING_MODEL', 'WORK_EMBEDDING_DIMENSIONS', 'WORK_MAX_REQUESTS',
                'OPENAI_API_KEY', 'OPENAI_MODEL', 'OPENAI_TIMEOUT_SECONDS', 'OPENAI_MAX_OUTPUT_TOKENS',
                'AI_EXTERNAL_ENABLED', 'AI_POLICY_FILE')
            $export = 'import json,sys; from dotenv import dotenv_values; d=dotenv_values(sys.argv[1]); print(json.dumps({k:d[k] for k in sys.argv[2:] if d.get(k) is not None}))'
            $settingsJson = & $python -c $export $dotenv @jobSettings
            if ($LASTEXITCODE -ne 0) { throw 'Could not read the worker settings.' }
            foreach ($setting in ($settingsJson | ConvertFrom-Json -AsHashtable).GetEnumerator()) {
                if ($null -eq [Environment]::GetEnvironmentVariable($setting.Key)) {
                    $workerEnvironment[$setting.Key] = $setting.Value
                }
            }
        }
        Start-ManagedProcess -Name worker -Program $python -Arguments '-m app.worker' `
            -Directory $backend -Environment $workerEnvironment -State $state
        $started.Add('worker')
    }
    Wait-LocalReady -Name worker -State $state -Probe {
        try { return (Invoke-RestMethod 'http://127.0.0.1:8000/api/ready' -Headers $readinessHeaders -TimeoutSec 3).worker }
        catch { return $false }
    }

    if ('frontend' -notin $active) {
        Start-ManagedProcess -Name frontend -Program $node -Arguments 'node_modules/vite/bin/vite.js preview --configLoader runner' `
            -Directory $frontend -Environment $privateEnvironment -State $state
        $started.Add('frontend')
    }
    Wait-LocalReady -Name frontend -State $state -Probe {
        try { return (Invoke-RestMethod "$LocalOrigin/api/ready" -TimeoutSec 3).ready }
        catch { return $false }
    }
    Write-Host "Reader Assistant is running at $LocalOrigin"
    Write-Host 'Use .\stop.ps1 to stop it. Logs: .local/runtime/logs/'
} catch {
    foreach ($name in $ProcessOrder) {
        if ($name -in $started) {
            try { Stop-ManagedProcess $name $state }
            catch { Write-Warning "Could not stop $name. Check .local/runtime/logs/." }
        }
    }
    throw
} finally { $lock.Dispose() }
