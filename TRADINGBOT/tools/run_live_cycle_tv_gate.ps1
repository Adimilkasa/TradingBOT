[CmdletBinding()]
param(
  [string]$DebugAddress = "127.0.0.1:9223",
  [int]$EverySeconds = 600,
  [switch]$Loop
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Always run from TRADINGBOT folder
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location (Resolve-Path (Join-Path $scriptDir ".."))

$py = Resolve-Path (Join-Path (Resolve-Path "..").Path ".venv\Scripts\python.exe")

function Get-TvSymbolsFromActiveSlots {
  $slotsJson = Get-Content "active_slots.json" -Raw | ConvertFrom-Json
  $slots = $slotsJson.slots

  $a = $slots.A.symbol
  $b = $slots.B.symbol

  if (-not $a -or -not $b) {
    throw "active_slots.json missing slots A/B symbols"
  }

  function ToTv($ccxtSym) {
    # e.g. "BNB/USDT:USDT" -> "BYBIT:BNBUSDT.P"
    $base = ($ccxtSym -split "/")[0]
    if (-not $base) { throw "Cannot parse base from symbol: $ccxtSym" }
    return "BYBIT:${base}USDT.P"
  }

  return @(
    (ToTv $a),
    (ToTv $b)
  )
}

function Run-Once {
  Write-Host "[cycle] gatekeeper..." -ForegroundColor Cyan
  & $py "tools\gatekeeper_update_slots.py"
  if ($LASTEXITCODE -ne 0) { throw "Gatekeeper failed with exit code $LASTEXITCODE" }

  $tvSyms = Get-TvSymbolsFromActiveSlots
  $tvSymbolsEnv = ($tvSyms -join ",")

  Write-Host "[cycle] tv symbols: $tvSymbolsEnv" -ForegroundColor Cyan

  # Capture + strict collage (2 symbols x 15m/5m).
  $env:TV_DEBUG_ADDRESS = $DebugAddress
  $env:TV_SYMBOLS = $tvSymbolsEnv
  $env:TV_INTERVALS = "15,5"
  $env:TV_MAKE_COLLAGE = "1"
  $env:TV_COLLAGE_FROM_EXISTING = "0"

  # Hard safety: never publish bad collages.
  $env:TV_COLLAGE_STRICT = "1"
  $env:TV_COLLAGE_VALIDATE_NONBLANK = "1"
  $env:TV_COLLAGE_REQUIRE_FRESH = "1"
  $env:TV_MAX_SCREENSHOT_AGE_SECONDS = "900"

  # Capture robustness
  $env:TV_CAPTURE_RETRIES = "2"
  $env:TV_POST_LOAD_SLEEP_SECONDS = "6"
  $env:TV_BLANK_DETECT = "1"
  $env:TV_BLANK_RECHECKS = "3"
  $env:TV_BLANK_RECHECK_SLEEP_SECONDS = "2"
  $env:TV_BLANK_RECHECK_CLICK = "1"
  $env:TV_BLANK_RECHECK_REFRESH = "0"

  Write-Host "[cycle] capture + strict collage..." -ForegroundColor Cyan
  & $py "tools\tv_capture_batch.py"
  if ($LASTEXITCODE -ne 0) {
    throw "tv_capture_batch failed with exit code $LASTEXITCODE (pipeline must stop here)"
  }

  # Refresh briefs for current slot symbols, then promote pending slots.
  $slotSyms = @()
  try {
    $slotsJson = Get-Content "active_slots.json" -Raw | ConvertFrom-Json
    $slotSyms = @([string]$slotsJson.slots.A.symbol, [string]$slotsJson.slots.B.symbol)
  } catch {
    $slotSyms = @()
  }

  if (-not $slotSyms -or $slotSyms.Count -ne 2 -or -not $slotSyms[0] -or -not $slotSyms[1]) {
    throw "Cannot read slot symbols after collage"
  }

  Write-Host "[cycle] refresh briefs..." -ForegroundColor Cyan
  $env:BRIEF_SYMBOLS = ($slotSyms -join ",")
  $env:DAILY_FALLBACK_TIMEFRAMES = "15m,1h,5m"
  & $py "tools\refresh_strategic_briefs.py"
  if ($LASTEXITCODE -ne 0) {
    throw "refresh_strategic_briefs failed with exit code $LASTEXITCODE"
  }

  Write-Host "[cycle] promote pending slots..." -ForegroundColor Cyan
  & $py "tools\promote_pending_slots.py"
  if ($LASTEXITCODE -ne 0) {
    throw "promote_pending_slots failed with exit code $LASTEXITCODE"
  }

  Remove-Item Env:BRIEF_SYMBOLS -ErrorAction SilentlyContinue
  Remove-Item Env:DAILY_FALLBACK_TIMEFRAMES -ErrorAction SilentlyContinue

  Write-Host "[cycle] OK: collage published to ai_tv_screen.json" -ForegroundColor Green
}

if ($Loop) {
  while ($true) {
    try {
      Run-Once
    } catch {
      Write-Host "[cycle] ERROR: $($_.Exception.Message)" -ForegroundColor Red
      # Fail fast: stop looping so you notice.
      exit 2
    }

    Start-Sleep -Seconds $EverySeconds
  }
} else {
  Run-Once
}
