<#
.SYNOPSIS
  Start/stop the portable PostgreSQL and Garnet (Redis-compatible) servers
  that live in .local\ -- no Docker, no admin rights, no system changes.

.EXAMPLE
  .\scripts\services.ps1 init     # one-time: create .env password + database cluster
  .\scripts\services.ps1 start
  .\scripts\services.ps1 status
  .\scripts\services.ps1 stop

  Everything lives under .local\. Deleting that folder removes it completely.
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('init', 'start', 'stop', 'status')]
    [string]$Command
)

$ErrorActionPreference = 'Stop'
$Root      = Split-Path -Parent $PSScriptRoot
$Local     = Join-Path $Root '.local'
$PgBin     = Join-Path $Local 'pg\pgsql\bin'
$PgData    = Join-Path $Local 'pgdata'
$LogDir    = Join-Path $Local 'logs'
$GarnetExe = Join-Path $Local 'garnet\net10.0\GarnetServer.exe'
$GarnetPid = Join-Path $Local 'garnet.pid'
$DotnetDir = Join-Path $Local 'dotnet'
$PromExe   = Join-Path $Local 'prometheus\prometheus.exe'
$PromPid   = Join-Path $Local 'prometheus.pid'
$EnvFile   = Join-Path $Root '.env'

function Read-DotEnv {
    $values = @{}
    if (-not (Test-Path $EnvFile)) { return $values }
    foreach ($line in Get-Content $EnvFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $values[$Matches[1]] = $Matches[2]
        }
    }
    return $values
}

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Ensure-EnvFile {
    if (-not (Test-Path $EnvFile)) {
        Copy-Item (Join-Path $Root '.env.example') $EnvFile
        Write-Host 'Created .env from .env.example'
    }
    $content = Get-Content $EnvFile -Raw
    if ($content -match 'POSTGRES_PASSWORD=change-me-locally') {
        $bytes = New-Object byte[] 24
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        # URL-safe characters only, so the password never breaks a connection URL.
        $password = [Convert]::ToBase64String($bytes).Replace('+', 'A').Replace('/', 'B').TrimEnd('=')
        $content = $content -replace 'POSTGRES_PASSWORD=change-me-locally', "POSTGRES_PASSWORD=$password"
        Set-Content -Path $EnvFile -Value $content -NoNewline -Encoding utf8
        Write-Host 'Generated a random local POSTGRES_PASSWORD in .env'
    }
}

function Invoke-Init {
    Ensure-EnvFile
    $cfg = Read-DotEnv
    if (Test-Path (Join-Path $PgData 'PG_VERSION')) {
        Write-Host "Database cluster already exists at $PgData (skipping initdb)"
    } else {
        New-Item -ItemType Directory -Force $LogDir | Out-Null
        $pwFile = Join-Path $Local 'pwfile.tmp'
        try {
            Set-Content -Path $pwFile -Value $cfg['POSTGRES_PASSWORD'] -NoNewline -Encoding ascii
            & (Join-Path $PgBin 'initdb.exe') -D $PgData -U $cfg['POSTGRES_USER'] `
                --pwfile=$pwFile --auth=scram-sha-256 --encoding=UTF8 --locale=C
            if ($LASTEXITCODE -ne 0) { throw 'initdb failed' }
        } finally {
            Remove-Item $pwFile -ErrorAction SilentlyContinue
        }
    }
    Invoke-Start

    # Create the app database and a separate one for tests (idempotent).
    $env:PGPASSWORD = $cfg['POSTGRES_PASSWORD']
    $conn = @('-h', 'localhost', '-p', $cfg['POSTGRES_PORT'], '-U', $cfg['POSTGRES_USER'])
    foreach ($db in @($cfg['POSTGRES_DB'], "$($cfg['POSTGRES_DB'])_test")) {
        $exists = & (Join-Path $PgBin 'psql.exe') @conn -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'"
        if ($exists -eq '1') {
            Write-Host "Database $db already exists"
        } else {
            & (Join-Path $PgBin 'createdb.exe') @conn $db
            if ($LASTEXITCODE -ne 0) { throw "createdb $db failed" }
            Write-Host "Created database $db"
        }
    }
}

function Invoke-Start {
    $cfg = Read-DotEnv
    New-Item -ItemType Directory -Force $LogDir | Out-Null

    # PostgreSQL: only listens on this computer (localhost), never the network.
    if (Test-Port ([int]$cfg['POSTGRES_PORT'])) {
        Write-Host "PostgreSQL: already listening on $($cfg['POSTGRES_PORT'])"
    } else {
        # Launched in its own hidden window: the server inherits pg_ctl's
        # console handles, and piping them here would block this script forever.
        $p = Start-Process -FilePath (Join-Path $PgBin 'pg_ctl.exe') -WindowStyle Hidden -PassThru `
            -ArgumentList '-D', "`"$PgData`"", '-l', "`"$(Join-Path $LogDir 'postgres.log')`"", `
                '-o', "`"-p $($cfg['POSTGRES_PORT']) -c listen_addresses=localhost`"", '-w', 'start'
        $p.WaitForExit()
        if ($p.ExitCode -ne 0) { throw 'PostgreSQL failed to start; see .local\logs\postgres.log' }
        Write-Host "PostgreSQL: started on port $($cfg['POSTGRES_PORT'])"
    }

    # Garnet (Redis protocol). Bound to 127.0.0.1, memory capped at 256 MB.
    if (Test-Port 6379) {
        Write-Host 'Garnet: already listening on 6379'
    } else {
        $env:DOTNET_ROOT = $DotnetDir
        $p = Start-Process -FilePath $GarnetExe -WindowStyle Hidden -PassThru `
            -ArgumentList '--port', '6379', '--bind', '127.0.0.1', '-m', '256m', '--index', '64m' `
            -RedirectStandardOutput (Join-Path $LogDir 'garnet.log') `
            -RedirectStandardError (Join-Path $LogDir 'garnet.err.log')
        Set-Content $GarnetPid $p.Id
        for ($i = 0; $i -lt 40 -and -not (Test-Port 6379); $i++) { Start-Sleep -Milliseconds 250 }
        if (-not (Test-Port 6379)) { throw 'Garnet failed to start; see .local\logs\garnet*.log' }
        Write-Host "Garnet: started (pid $($p.Id))"
    }

    # Prometheus (optional: only if it has been downloaded into .local\prometheus).
    if (-not (Test-Path $PromExe)) {
        Write-Host 'Prometheus: not installed (optional)'
    } elseif (Test-Port 9090) {
        Write-Host 'Prometheus: already listening on 9090'
    } else {
        $p = Start-Process -FilePath $PromExe -WindowStyle Hidden -PassThru `
            -ArgumentList "--config.file=`"$(Join-Path $Root 'infra\prometheus.yml')`"",
                          "--storage.tsdb.path=`"$(Join-Path $Local 'prometheus-data')`"",
                          '--storage.tsdb.retention.time=7d', '--web.listen-address=127.0.0.1:9090' `
            -RedirectStandardOutput (Join-Path $LogDir 'prometheus.log') `
            -RedirectStandardError (Join-Path $LogDir 'prometheus.err.log')
        Set-Content $PromPid $p.Id
        for ($i = 0; $i -lt 40 -and -not (Test-Port 9090); $i++) { Start-Sleep -Milliseconds 250 }
        if (-not (Test-Port 9090)) { throw 'Prometheus failed to start; see .local\logs\prometheus*.log' }
        Write-Host "Prometheus: started on http://127.0.0.1:9090 (pid $($p.Id))"
    }
}

function Invoke-Stop {
    if (Test-Path (Join-Path $PgData 'postmaster.pid')) {
        & (Join-Path $PgBin 'pg_ctl.exe') -D $PgData -m fast -w stop
    } else {
        Write-Host 'PostgreSQL: not running'
    }
    if (Test-Path $GarnetPid) {
        $id = [int](Get-Content $GarnetPid)
        $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
        if ($proc -and $proc.Path -eq $GarnetExe) {
            Stop-Process -Id $id -Confirm:$false
            Write-Host "Garnet: stopped (pid $id)"
        }
        Remove-Item $GarnetPid
    } else {
        Write-Host 'Garnet: not running'
    }
    if (Test-Path $PromPid) {
        $id = [int](Get-Content $PromPid)
        $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
        if ($proc -and $proc.Path -eq $PromExe) {
            Stop-Process -Id $id -Confirm:$false
            Write-Host "Prometheus: stopped (pid $id)"
        }
        Remove-Item $PromPid
    }
}

function Show-Status {
    $cfg = Read-DotEnv
    $pg = if (Test-Port ([int]$cfg['POSTGRES_PORT'])) { 'running' } else { 'stopped' }
    $rd = if (Test-Port 6379) { 'running' } else { 'stopped' }
    Write-Host "PostgreSQL ($($cfg['POSTGRES_PORT'])): $pg"
    Write-Host "Garnet/Redis (6379): $rd"
    if (Test-Path $PromExe) {
        $pr = if (Test-Port 9090) { 'running' } else { 'stopped' }
        Write-Host "Prometheus (9090): $pr"
    }
}

switch ($Command) {
    'init'   { Invoke-Init }
    'start'  { Invoke-Start }
    'stop'   { Invoke-Stop }
    'status' { Show-Status }
}
