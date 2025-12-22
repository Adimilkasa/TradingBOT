param(
  [int]$IntervalMinutes = 10
)

$ErrorActionPreference = 'Stop'

$TradingBotDir = (Resolve-Path (Join-Path $PSScriptRoot ".."))
$RepoRoot = (Resolve-Path (Join-Path $TradingBotDir ".."))

function Convert-GatekeeperSymbolToTv {
  param([Parameter(Mandatory=$true)][string]$Symbol)
  # HARD RULE: Bybit USDT Perpetual -> TradingView uses BYBIT:{SYMBOL}.P
  # Example: ENA/USDT:USDT -> ENAUSDT.P
  if ($Symbol -notmatch "/") {
    $s = (($Symbol -replace ":.*$", "").ToUpper())
    if ($s -like "*.P") { return $s }
    return ($s + ".P")
  }
  $parts = $Symbol.Split("/")
  if ($parts.Count -lt 2) { return ($Symbol -replace ":.*$", "") }
  $base = $parts[0]
  $quote = ($parts[1] -replace ":.*$", "")
  return (("$base$quote").ToUpper() + ".P")
}

function Get-ActiveSlotSymbols {
  $slotsPath = Join-Path $TradingBotDir "active_slots.json"
  if (-not (Test-Path $slotsPath)) { return $null }
  try {
    $data = Get-Content -Raw -Path $slotsPath | ConvertFrom-Json
    $a = $data.slots.A.symbol
    $b = $data.slots.B.symbol
    if (-not $a -or -not $b) { return $null }
    return @($a, $b)
  } catch {
    return $null
  }
}

function Mark-VisionInvalidSlots {
  param(
    [Parameter(Mandatory=$true)][string[]]$InvalidCcxtSymbols,
    [string]$Reason = "symbol_not_supported_on_tradingview"
  )

  $slotsPath = Join-Path $TradingBotDir "active_slots.json"
  if (-not (Test-Path $slotsPath)) { return }
  try {
    $data = Get-Content -Raw -Path $slotsPath | ConvertFrom-Json
    foreach ($slotName in @('A','B')) {
      $sym = $data.slots.$slotName.symbol
      if ($InvalidCcxtSymbols -contains [string]$sym) {
        $data.slots.$slotName.vision_invalid = $true
        $data.slots.$slotName.vision_invalid_reason = $Reason
      }
    }
    $data | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 -Path $slotsPath
  } catch {
    return
  }
}

function Invoke-Preflight {
  param(
    [Parameter(Mandatory=$true)][string[]]$TvSymbols
  )

  $PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
  $PreflightScript = Join-Path $TradingBotDir "tools\tv_symbol_preflight.py"
  if (-not (Test-Path $PythonExe)) { throw "Python venv not found at: $PythonExe" }
  if (-not (Test-Path $PreflightScript)) { throw "Preflight script not found at: $PreflightScript" }

  Push-Location $TradingBotDir
  try {
    $env:TV_EXCHANGE = "BYBIT"
    $env:TV_SYMBOLS = ($TvSymbols -join ",")
    $env:TV_PREFLIGHT_INTERVAL = "15"
    $out = & $PythonExe $PreflightScript 2>&1 | Out-String
    $code = $LASTEXITCODE
    return @{ ExitCode = $code; Output = $out }
  } finally {
    Pop-Location
  }
}

# ----- Config you can edit -----
# 4 tiles (2 symbols x 2 intervals): row1=first symbol, row2=second symbol; cols=intervals order
# Example layout (Intervals = 15,5):
#   SYM1 15m | SYM1 5m
#   SYM2 15m | SYM2 5m
$slotSyms = Get-ActiveSlotSymbols
if (-not $slotSyms) {
  throw "active_slots.json missing/invalid; refusing to run collage (no fallbacks allowed)."
}

# HARD RULE: Vision charts must always be BYBIT + .P
$tv1 = Convert-GatekeeperSymbolToTv $slotSyms[0]
$tv2 = Convert-GatekeeperSymbolToTv $slotSyms[1]

# Preflight + immediate rotation on invalid symbols (up to 3 attempts)
$maxAttempts = 3
for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
  $pf = Invoke-Preflight -TvSymbols @($tv1, $tv2)
  if ($pf.ExitCode -eq 0) { break }

  # Parse invalid list from JSON output
  $invalidTv = @()
  try {
    $obj = ($pf.Output | Select-Object -Last 1) | ConvertFrom-Json
    $invalidTv = @($obj.invalid_symbols)
  } catch {
    $invalidTv = @()
  }

  if (-not $invalidTv -or $invalidTv.Count -eq 0) {
    throw "TradingView preflight failed (attempt $attempt/$maxAttempts). Output: $($pf.Output)"
  }

  # Map invalid TV symbols back to CCXT slot symbols
  $invalidCcxt = @()
  foreach ($inv in $invalidTv) {
    $invBase = ([string]$inv).ToUpper().Replace('.P','')
    foreach ($ccxtSym in $slotSyms) {
      $tvSym = (Convert-GatekeeperSymbolToTv $ccxtSym).ToUpper().Replace('.P','')
      if ($tvSym -eq $invBase) {
        $invalidCcxt += [string]$ccxtSym
      }
    }
  }

  if ($invalidCcxt.Count -eq 0) {
    throw "Preflight returned invalid symbols that do not match slots. Output: $($pf.Output)"
  }

  Mark-VisionInvalidSlots -InvalidCcxtSymbols $invalidCcxt

  # Force Gatekeeper to replace invalid symbols immediately by excluding them from selection.
  Push-Location $TradingBotDir
  try {
    $pyLocal = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $pyLocal)) { throw "Python venv not found at: $pyLocal" }
    $env:GATEKEEPER_EXCLUDE_SYMBOLS = ($invalidCcxt -join ',')
    & $pyLocal .\tools\gatekeeper_update_slots.py | Out-Null
  } finally {
    Remove-Item Env:GATEKEEPER_EXCLUDE_SYMBOLS -ErrorAction SilentlyContinue
    Pop-Location
  }

  Start-Sleep -Seconds 1
  $slotSyms = Get-ActiveSlotSymbols
  if (-not $slotSyms) { throw "active_slots.json became invalid after rotation." }
  $tv1 = Convert-GatekeeperSymbolToTv $slotSyms[0]
  $tv2 = Convert-GatekeeperSymbolToTv $slotSyms[1]
  if ($attempt -eq $maxAttempts) {
    throw "Unable to find TradingView-valid slot symbols after $maxAttempts attempts."
  }
}

$Symbols = $tv1 + "," + $tv2
$Intervals = "15,5"
$Exchange = "BYBIT"
$DebugAddress = "127.0.0.1:9222"
$CollageFormat = "jpg"  # jpg|png
$MakeCollage = "1"
$CollageWidth = "1920"      # pixels (final collage width)
$CollageQuality = "95"      # JPEG quality 30-95

# ----- Derived paths -----
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$BatchScript = Join-Path $TradingBotDir "tools\tv_capture_batch.py"

# If Chrome is not running in debug mode, we start it with a dedicated profile.
# Keep this profile logged into TradingView.
$ProfileDir = Join-Path $RepoRoot ".tv_profile"
New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null

$ChromeArgs = @(
  "--remote-debugging-port=9222",
  "--user-data-dir=$ProfileDir",
  "--new-window",
  "https://www.tradingview.com/chart/"
)

function Test-DebugPort {
  try {
    $resp = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "http://127.0.0.1:9222/json/version"
    return ($resp.StatusCode -eq 200)
  } catch {
    return $false
  }
}

function Start-ChromeDebug {
  $chromeCandidates = @(
    "C:\Program Files\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
  )

  $chromeExe = $chromeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $chromeExe) {
    throw "chrome.exe not found in Program Files. Install Chrome or update run_tv_collage_task.ps1 with correct path."
  }

  Start-Process -FilePath $chromeExe -ArgumentList $ChromeArgs | Out-Null
}

if (-not (Test-Path $PythonExe)) {
  throw "Python venv not found at: $PythonExe"
}

if (-not (Test-Path $BatchScript)) {
  throw "Batch script not found at: $BatchScript"
}

# Ensure Chrome debug is available
if (-not (Test-DebugPort)) {
  Start-ChromeDebug
  Start-Sleep -Seconds 3
}

# Wait a little for Chrome to expose the DevTools endpoint
$tries = 0
while (-not (Test-DebugPort)) {
  $tries++
  if ($tries -ge 15) { break }
  Start-Sleep -Seconds 1
}

if (-not (Test-DebugPort)) {
  throw "Chrome DevTools endpoint not available at http://127.0.0.1:9222. Make sure Chrome is started with --remote-debugging-port=9222."
}

# Run capture + collage
Push-Location $TradingBotDir
try {
  $env:TV_SYMBOLS = $Symbols
  $env:TV_INTERVALS = $Intervals
  $env:TV_EXCHANGE = $Exchange
  $env:TV_DEBUG_ADDRESS = $DebugAddress
  $env:TV_SCREENSHOTS_DIR = ".runtime\\screenshots"
  $env:TV_MAKE_COLLAGE = $MakeCollage
  $env:TV_COLLAGE_FORMAT = $CollageFormat
  $env:TV_COLLAGE_WIDTH = $CollageWidth
  $env:TV_COLLAGE_QUALITY = $CollageQuality
  $env:TV_CAPTURE_RETRIES = "6"
  $env:TV_POST_LOAD_SLEEP_SECONDS = "10"
  $env:TV_BLANK_DETECT = "1"
  # IMPORTANT: No cropping tools. Full screenshots only; 5m framing is tuned manually in TradingView.
  $env:TV_CHART_ELEMENT_SCREENSHOT = "0"
  $env:TV_5M_ENFORCE_FRAMING = "0"

  & $PythonExe $BatchScript
  $exit = $LASTEXITCODE
  if ($exit -ne 0) {
    throw "tv_capture_batch.py failed (exit=$exit)"
  }
} finally {
  Pop-Location
}

# After a successful collage publish, refresh briefs for the same slot symbols.
# Only then do we promote PENDING -> ACTIVE (tradable).
$BriefScript = Join-Path $TradingBotDir "tools\refresh_strategic_briefs.py"
$PromoteScript = Join-Path $TradingBotDir "tools\promote_pending_slots.py"
if (-not (Test-Path $BriefScript)) { throw "Brief refresh script not found at: $BriefScript" }
if (-not (Test-Path $PromoteScript)) { throw "Promote script not found at: $PromoteScript" }

Push-Location $TradingBotDir
try {
  $env:BRIEF_SYMBOLS = ($slotSyms -join ',')
  # Collage-only setups often don't have true daily/1h screenshots.
  $env:DAILY_FALLBACK_TIMEFRAMES = "15m,1h,5m"

  & $PythonExe $BriefScript
  $bExit = $LASTEXITCODE
  if ($bExit -ne 0) {
    throw "refresh_strategic_briefs.py failed (exit=$bExit)"
  }

  & $PythonExe $PromoteScript
  $pExit = $LASTEXITCODE
  if ($pExit -ne 0) {
    throw "promote_pending_slots.py failed (exit=$pExit)"
  }
} finally {
  Remove-Item Env:BRIEF_SYMBOLS -ErrorAction SilentlyContinue
  Remove-Item Env:DAILY_FALLBACK_TIMEFRAMES -ErrorAction SilentlyContinue
  Pop-Location
}
