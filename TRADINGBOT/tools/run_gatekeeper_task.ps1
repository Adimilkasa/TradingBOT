param(
  [int]$UniverseSize = 25,
  [int]$MinUniverseSize = 20,
  [int]$MaxUniverseSize = 30
)

$ErrorActionPreference = 'Stop'

$TradingBotDir = (Resolve-Path (Join-Path $PSScriptRoot ".."))
$RepoRoot = (Resolve-Path (Join-Path $TradingBotDir ".."))
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
  throw "Python venv not found at: $PythonExe"
}

Push-Location $TradingBotDir
try {
  $env:GATEKEEPER_UNIVERSE_SIZE = [string]$UniverseSize
  $env:GATEKEEPER_MIN_UNIVERSE_SIZE = [string]$MinUniverseSize
  $env:GATEKEEPER_MAX_UNIVERSE_SIZE = [string]$MaxUniverseSize

  & $PythonExe ".\\tools\\gatekeeper_update_slots.py"
} finally {
  Pop-Location
}
