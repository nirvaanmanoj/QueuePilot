<#
.SYNOPSIS
  Open the dispatcher (promotes due/retrying jobs, recovers expired leases)
  in its own window. Stop it with Ctrl+C.
#>
$backend = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend'
$cmd = "`$host.UI.RawUI.WindowTitle = 'QueuePilot dispatcher'; " +
       "`$env:LOG_FORMAT = 'text'; " +
       ".\.venv\Scripts\python.exe -m app.dispatcher --metrics-port 9100"
Start-Process powershell -WorkingDirectory $backend -ArgumentList '-NoExit', '-Command', $cmd
Write-Host 'Started dispatcher (metrics on :9100)'
