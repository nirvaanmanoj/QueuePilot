<#
.SYNOPSIS
  Run the whole QueuePilot system as hidden background processes.

.DESCRIPTION
  start   PostgreSQL, Garnet (Redis), Prometheus, then the API, dispatcher,
          workers and dashboard, all without windows. Logs go to .local\logs,
          process ids to .local\pids. They keep running after you close
          PowerShell, until `stop` or a restart.
  stop    Stop the app processes (add -All to also stop the databases).
  status  Show what is running and where.

.EXAMPLE
  .\scripts\queuepilot.ps1 start                 # 2 workers x 4 jobs each
  .\scripts\queuepilot.ps1 start -Workers 3
  .\scripts\queuepilot.ps1 status
  .\scripts\queuepilot.ps1 stop                  # app only
  .\scripts\queuepilot.ps1 stop -All             # app + databases
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('start', 'stop', 'status')]
    [string]$Command,
    [ValidateRange(1, 4)][int]$Workers = 2,
    [ValidateRange(1, 16)][int]$Concurrency = 4,
    [switch]$All
)

$ErrorActionPreference = 'Stop'
$Root     = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$Python   = Join-Path $Backend '.venv\Scripts\python.exe'
$Node     = (Get-Command node -ErrorAction Stop).Source
$Vite     = Join-Path $Frontend 'node_modules\vite\bin\vite.js'
$LogDir   = Join-Path $Root '.local\logs'
$PidDir   = Join-Path $Root '.local\pids'
New-Item -ItemType Directory -Force $LogDir, $PidDir | Out-Null

function Invoke-Quiet([string]$What, [scriptblock]$Body) {
    # Windows PowerShell 5.1 turns anything a program writes to stderr into an
    # error record, and with ErrorActionPreference=Stop that aborts the script,
    # even for harmless progress messages (alembic logs to stderr). So judge
    # external programs by their exit code only, and keep their output in a log.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Body *> (Join-Path $LogDir "$What.log")
        if ($LASTEXITCODE) { throw "$What failed; see .local\logs\$What.log" }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Test-Port([int]$Port) {
    [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Get-Running([string]$Name) {
    $file = Join-Path $PidDir "$Name.pid"
    if (-not (Test-Path $file)) { return $null }
    $proc = Get-Process -Id ([int](Get-Content $file)) -ErrorAction SilentlyContinue
    # After a reboot Windows may hand the saved number to an unrelated program.
    # Ours always started before its pid file was written; a stranger started later.
    if ($proc -and $proc.StartTime -gt (Get-Item $file).LastWriteTime.AddSeconds(2)) { $proc = $null }
    if (-not $proc) { Remove-Item $file -ErrorAction SilentlyContinue }
    return $proc
}

function Start-Hidden([string]$Name, [string]$Exe, [string[]]$Arguments, [string]$Cwd, [int]$Port) {
    if (Get-Running $Name) { Write-Host ("  {0,-11} already running" -f $Name); return }
    if ($Port -and (Test-Port $Port)) {
        Write-Host ("  {0,-11} port $Port is already in use by another program; skipped" -f $Name) -ForegroundColor Yellow
        return
    }
    $p = Start-Process -FilePath $Exe -ArgumentList $Arguments -WorkingDirectory $Cwd -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $LogDir "$Name.log") `
        -RedirectStandardError (Join-Path $LogDir "$Name.err.log")
    Set-Content (Join-Path $PidDir "$Name.pid") $p.Id
    if ($Port) {
        for ($i = 0; $i -lt 120 -and -not (Test-Port $Port); $i++) {
            if ($p.HasExited) { break }
            Start-Sleep -Milliseconds 250
        }
        if (-not (Test-Port $Port)) {
            throw "$Name did not start; see .local\logs\$Name.err.log"
        }
    }
    Write-Host ("  {0,-11} started (pid {1})" -f $Name, $p.Id)
}

function Stop-Hidden([string]$Name) {
    $proc = Get-Running $Name
    if (-not $proc) { return }
    # /T: the whole tree (the venv launcher, the real interpreter, job processes).
    # Jobs that were mid-run are recovered automatically when their lease expires.
    taskkill /PID $proc.Id /T /F | Out-Null
    Remove-Item (Join-Path $PidDir "$Name.pid") -ErrorAction SilentlyContinue
    Write-Host ("  {0,-11} stopped" -f $Name)
}

function Update-DashboardBuild {
    $index = Join-Path $Frontend 'dist\index.html'
    $stale = -not (Test-Path $index)
    if (-not $stale) {
        $built = (Get-Item $index).LastWriteTime
        $stale = [bool](Get-ChildItem (Join-Path $Frontend 'src'), (Join-Path $Frontend 'index.html') -Recurse -File |
            Where-Object { $_.LastWriteTime -gt $built } | Select-Object -First 1)
    }
    if ($stale) {
        Write-Host '  dashboard   building (source changed since last build)...'
        Push-Location $Frontend
        try { Invoke-Quiet 'dashboard-build' { npm run --silent build } }
        finally { Pop-Location }
    }
}

$AppProcesses = @('dashboard') + (1..4 | ForEach-Object { "worker-$_" }) + @('dispatcher', 'api')

switch ($Command) {
    'start' {
        Write-Host 'Infrastructure:'
        & (Join-Path $PSScriptRoot 'services.ps1') start | ForEach-Object { "  $_" } | Write-Host

        Write-Host 'Database migrations:'
        Push-Location $Backend
        try { Invoke-Quiet 'migrations' { & $Python -m alembic upgrade head } }
        finally { Pop-Location }
        Write-Host '  up to date'

        Write-Host 'QueuePilot (hidden, logs in .local\logs):'
        Start-Hidden 'api' $Python @('-m', 'uvicorn', 'app.api.main:app', '--host', '127.0.0.1', '--port', '8000') $Backend 8000
        Start-Hidden 'dispatcher' $Python @('-m', 'app.dispatcher', '--metrics-port', '9100') $Backend 9100
        # Together the workers always cover every role.
        $names = 'Ana', 'Ben', 'Cara', 'Dev'
        $roles = @{
            1 = @('writer,data,web,general')
            2 = @('writer,general', 'data,web')
            3 = @('writer,general', 'data', 'web')
            4 = @('writer', 'data', 'web', 'general')
        }[$Workers]
        foreach ($i in 1..$Workers) {
            Start-Hidden "worker-$i" $Python @('-m', 'app.worker', '--concurrency', "$Concurrency",
                '--worker-id', $names[$i - 1], '--roles', $roles[$i - 1], '--metrics-port', "$(9100 + $i)") $Backend (9100 + $i)
        }
        Update-DashboardBuild
        # The optimised production build, served by Vite's preview server
        # (which also forwards /api/* to the API, like in development).
        Start-Hidden 'dashboard' $Node @("`"$Vite`"", 'preview', '--host', '127.0.0.1', '--port', '5173', '--strictPort') $Frontend 5173

        Write-Host ''
        Write-Host 'Open the dashboard:  http://localhost:5173' -ForegroundColor Green
        Write-Host 'API docs:            http://localhost:8000/docs'
        Write-Host 'Prometheus:          http://localhost:9090'
        Write-Host 'Stop with:           .\scripts\queuepilot.ps1 stop'
    }
    'stop' {
        Write-Host 'Stopping QueuePilot:'
        foreach ($name in $AppProcesses) { Stop-Hidden $name }
        if ($All) { & (Join-Path $PSScriptRoot 'services.ps1') stop }
    }
    'status' {
        & (Join-Path $PSScriptRoot 'services.ps1') status
        foreach ($name in @('api', 'dispatcher') + (1..4 | ForEach-Object { "worker-$_" }) + @('dashboard')) {
            $proc = Get-Running $name
            if ($proc) { Write-Host ("{0,-20} running (pid {1})" -f $name, $proc.Id) }
            elseif ($name -notlike 'worker-*') { Write-Host ("{0,-20} stopped" -f $name) }
        }
    }
}
