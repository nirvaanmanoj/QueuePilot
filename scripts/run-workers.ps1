<#
.SYNOPSIS
  Open N worker processes, each in its own window so you can watch its log.

.EXAMPLE
  .\scripts\run-workers.ps1                 # 2 workers x 4 concurrent jobs
  .\scripts\run-workers.ps1 -Count 3 -Concurrency 2

  Stop a worker gracefully with Ctrl+C in its window.
#>
param(
    [ValidateRange(1, 16)][int]$Count = 2,
    [ValidateRange(1, 64)][int]$Concurrency = 4
)

$backend = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend'
foreach ($i in 1..$Count) {
    # Worker N serves Prometheus metrics on port 9100+N (infra/prometheus.yml scrapes 9101-9104).
    $metricsPort = 9100 + $i
    $cmd = "`$host.UI.RawUI.WindowTitle = 'QueuePilot worker $i'; " +
           "`$env:LOG_FORMAT = 'text'; " +
           ".\.venv\Scripts\python.exe -m app.worker --concurrency $Concurrency --metrics-port $metricsPort"
    Start-Process powershell -WorkingDirectory $backend -ArgumentList '-NoExit', '-Command', $cmd
    Write-Host "Started worker $i (concurrency $Concurrency, metrics on :$metricsPort)"
}
