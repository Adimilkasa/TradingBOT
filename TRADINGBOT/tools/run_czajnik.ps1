param(
  [switch]$Live
)

Write-Host "[DISABLED] Legacy czajnik is disabled. Use czajnik2 only." -ForegroundColor Yellow
Write-Host "Hint: use tools/restart_and_start_tvha_plus_czajnik2.ps1 -Mode LIVE -RestartCzajnik2" -ForegroundColor Yellow
exit 1

$ErrorActionPreference = "Stop"

$tradingBotDir = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$workspaceRoot = Split-Path -Parent $tradingBotDir

$py = Join-Path $workspaceRoot ".venv\Scripts\python.exe"
$runner = Join-Path $tradingBotDir "tools\beat_ha_slot_runner.py"

if (-not (Test-Path $py)) { throw "Missing venv python at: $py" }
if (-not (Test-Path $runner)) { throw "Missing runner at: $runner" }

if ($Live) {
  $env:ENABLE_LIVE_TRADING = $env:ENABLE_LIVE_TRADING ?? "1"
}

Write-Host "Starting czajnik (BEAT reserved slot) | Live=$Live" 

& $py -u $runner @(
  $(if ($Live) { "--live" } else { $null })
)