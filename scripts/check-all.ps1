<#
.SYNOPSIS
  Run every check QueuePilot has, then print a pass/fail summary.

.EXAMPLE
  .\scripts\check-all.ps1                    # lint + backend tests + frontend checks
  .\scripts\check-all.ps1 -WithSimulation    # ...plus a 100-document chaos simulation

  Starts the portable PostgreSQL/Garnet first if they aren't running.
#>
param([switch]$WithSimulation)

$ErrorActionPreference = 'Continue'
$Root     = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$Python   = Join-Path $Backend '.venv\Scripts\python.exe'
$results  = [ordered]@{}

function Step([string]$Name, [scriptblock]$Body) {
    Write-Host "`n=== $Name ===" -ForegroundColor Cyan
    $started = Get-Date
    & $Body
    $ok = $LASTEXITCODE -eq 0
    $results[$Name] = @{ ok = $ok; seconds = [int]((Get-Date) - $started).TotalSeconds }
}

& (Join-Path $PSScriptRoot 'services.ps1') start | Out-Host

Step 'Lint (ruff)'           { Push-Location $Backend; & $Python -m ruff check app tests ..\demo; Pop-Location }
Step 'Migrations match code' { Push-Location $Backend; & $Python -m alembic check; Pop-Location }
Step 'Backend tests'         { Push-Location $Backend; & $Python -m pytest -q -p no:warnings; Pop-Location }
Step 'Frontend typecheck'    { Push-Location $Frontend; npm run --silent typecheck; Pop-Location }
Step 'Frontend tests'        { Push-Location $Frontend; npm test --silent; Pop-Location }
Step 'Frontend build'        { Push-Location $Frontend; npm run --silent build; Pop-Location }
if ($WithSimulation) {
    Step 'Chaos simulation (100 docs)' { & $Python (Join-Path $Root 'demo\simulate_documents.py') --documents 100 }
}

Write-Host "`n=== Summary ===" -ForegroundColor Cyan
$failed = 0
foreach ($name in $results.Keys) {
    $r = $results[$name]
    if ($r.ok) { Write-Host ("  PASS  {0,-30} {1,4}s" -f $name, $r.seconds) -ForegroundColor Green }
    else { Write-Host ("  FAIL  {0,-30} {1,4}s" -f $name, $r.seconds) -ForegroundColor Red; $failed++ }
}
exit $failed
