param(
  [switch]$Live
)

Write-Host "[DISABLED] Legacy BEAT slot runner (czajnik) is disabled. Use czajnik2 only." -ForegroundColor Yellow
Write-Host "Hint: use tools/restart_and_start_tvha_plus_czajnik2.ps1 -Mode LIVE -RestartCzajnik2" -ForegroundColor Yellow
exit 1

$ErrorActionPreference = "Stop"

$tradingBotDir = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$workspaceRoot = Split-Path -Parent $tradingBotDir

$py = Join-Path $workspaceRoot ".venv\Scripts\python.exe"
$runner = Join-Path $tradingBotDir "tools\beat_ha_slot_runner.py"

if (-not (Test-Path $py)) {
  throw "Missing venv python at: $py"
}
if (-not (Test-Path $runner)) {
  throw "Missing runner at: $runner"
}

# Reserve 1 global slot by limiting tv_ha_align to 2 open positions.
# (tv_ha_align default is 3 if env var is not set)
$env:TV_HA_MAX_OPEN_POSITIONS = $env:TV_HA_MAX_OPEN_POSITIONS ?? "2"

if ($Live) {
  # Hard safety guard.
  $env:ENABLE_LIVE_TRADING = $env:ENABLE_LIVE_TRADING ?? "1"
}

Write-Host "Running BEAT slot runner | Live=$Live | TV_HA_MAX_OPEN_POSITIONS=$($env:TV_HA_MAX_OPEN_POSITIONS)" 

& $py -u $runner @(
  $(if ($Live) { "--live" } else { $null })
)