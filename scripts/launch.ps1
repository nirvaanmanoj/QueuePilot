<#
  Used by "Start QueuePilot.bat" / "Stop QueuePilot.bat" (double-click files).

  The real work runs in a separate, invisible PowerShell. That way the hidden
  background processes are not attached to this visible window, so closing
  this window can never stop them, and the window can close by itself.
#>
param(
    [ValidateSet('start', 'stop')][string]$Command = 'start',
    [switch]$NoBrowser
)

$root   = Split-Path -Parent $PSScriptRoot
$script = Join-Path $PSScriptRoot 'queuepilot.ps1'
$logDir = Join-Path $root '.local\logs'
$log    = Join-Path $logDir "launcher-$Command.log"
New-Item -ItemType Directory -Force $logDir | Out-Null

$Host.UI.RawUI.WindowTitle = "QueuePilot - $Command"
if ($Command -eq 'start') {
    Write-Host 'Starting QueuePilot (up to a minute the first time)...' -ForegroundColor Cyan
} else {
    Write-Host 'Stopping QueuePilot...' -ForegroundColor Cyan
}

$extra = if ($Command -eq 'stop') { ' -All' } else { '' }
$p = Start-Process powershell -WindowStyle Hidden -PassThru -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
    "& '$script' $Command$extra *> '$log'"
)
$null = $p.Handle   # lets ExitCode be read after the process ends (PowerShell 5.1 quirk)
$p.WaitForExit()

Get-Content $log -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }

if ($p.ExitCode -ne 0) {
    Write-Host ''
    Write-Host 'Something went wrong. Details are in .local\logs\' -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}

if ($Command -eq 'start' -and -not $NoBrowser) {
    Start-Process 'http://localhost:5173'
    Write-Host ''
    Write-Host 'The dashboard is opening in your browser.' -ForegroundColor Green
    Write-Host 'QueuePilot keeps running in the background. Use "Stop QueuePilot" to stop it.'
} else {
    Write-Host ''
    Write-Host 'Done.' -ForegroundColor Green
}
Start-Sleep -Seconds 5
