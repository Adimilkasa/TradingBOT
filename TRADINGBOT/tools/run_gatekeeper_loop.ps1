param(
  [int]$IntervalMinutes = 10,
  [int]$UniverseSize = 25,
  [int]$MinUniverseSize = 20,
  [int]$MaxUniverseSize = 30
)

$ErrorActionPreference = 'Stop'

$TradingBotDir = (Resolve-Path (Join-Path $PSScriptRoot ".."))

while ($true) {
  try {
    & (Join-Path $TradingBotDir "tools\run_gatekeeper_task.ps1") -UniverseSize $UniverseSize -MinUniverseSize $MinUniverseSize -MaxUniverseSize $MaxUniverseSize
  } catch {
    Write-Host ('[GATEKEEPER] ' + $_.Exception.Message)
  }

  Start-Sleep -Seconds ([Math]::Max(60, [int]($IntervalMinutes * 60)))
}
