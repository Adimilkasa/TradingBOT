$ErrorActionPreference = 'Stop'

# Run from anywhere; anchor to TRADINGBOT root (parent of this tools folder)
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = Join-Path (Split-Path -Parent $root) '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
  # Fallback: use whatever python is on PATH
  $py = 'python'
}

& $py tools\quick_cycle.py
