# Runs TradingView capture from Windows Task Scheduler (every 10 minutes).
# Keeps everything self-contained: Task Scheduler calls this file.
#
# This uses the Gatekeeper slots (active_slots.json) to set TV_SYMBOLS automatically
# (one-shot run, then exit). No Selenium internals are modified.
#
# Optional: set any TV_* env vars here if you don't set them globally.

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path (Join-Path $ScriptDir '..')

Set-Location $RepoRoot

# Pick ONE interpreter for capture too. Override with BOT_PYTHON if you want.
$PythonExe = $env:BOT_PYTHON
if (-not $PythonExe) {
	$PythonExe = Join-Path $env:LocalAppData 'Programs\Python\Python314\python.exe'
}
if (-not (Test-Path $PythonExe)) {
	$PythonExe = 'python'
}

# --- Optional env configuration (uncomment/customize if needed) ---
# $env:TV_DEBUG_ADDRESS = '127.0.0.1:9222'
#
# IMPORTANT: The exchange code used by TradingView can differ from your execution venue (Bybit).
# In practice, many symbols are reliably available as BINANCE:* on TradingView.
# If you know your TV charts are on BYBIT and symbols validate there, set TV_EXCHANGE='BYBIT'.
#
# $env:TV_EXCHANGE = 'BINANCE'
# $env:TV_SYMBOL_SUFFIX = '.P'
# $env:TV_INTERVALS = '15,5'
# $env:TV_MAKE_COLLAGE = '1'
# $env:TV_COLLAGE_STRICT = '1'
# $env:TV_COLLAGE_REQUIRE_FRESH = '1'
# --- end optional env configuration ---

# Run once and exit (important for Task Scheduler so jobs don't overlap)
$env:TV_CAPTURE_RUN_ONCE = '1'

# If there are not 2 ACTIVE slots, don't hang the scheduled task forever.
if (-not $env:TV_CAPTURE_RUN_ONCE_TIMEOUT_SECONDS) { $env:TV_CAPTURE_RUN_ONCE_TIMEOUT_SECONDS = '45' }

# Safe defaults.
# Your setup: TradingView charts are BYBIT perpetuals, typically using .P suffix.
if (-not $env:TV_EXCHANGE) { $env:TV_EXCHANGE = 'BYBIT' }
if (-not $env:TV_SYMBOL_SUFFIX) { $env:TV_SYMBOL_SUFFIX = '.P' }
if (-not $env:TV_INTERVALS) { $env:TV_INTERVALS = '15,5' }

# Force collage mode for scheduled runs (avoid silent "only PNGs" behavior).
$env:TV_MAKE_COLLAGE = '1'
$env:TV_COLLAGE_STRICT = '1'
$env:TV_COLLAGE_REQUIRE_FRESH = '1'

# Improve reliability: TV sometimes needs extra time to render charts after navigation.
if (-not $env:TV_CAPTURE_RETRIES) { $env:TV_CAPTURE_RETRIES = '4' }
if (-not $env:TV_POST_LOAD_SLEEP_SECONDS) { $env:TV_POST_LOAD_SLEEP_SECONDS = '8' }
if (-not $env:TV_BLANK_RECHECKS) { $env:TV_BLANK_RECHECKS = '5' }

Write-Host "[tv_capture_scheduled] RepoRoot=$RepoRoot"
Write-Host "[tv_capture_scheduled] PythonExe=$PythonExe"
Write-Host "[tv_capture_scheduled] Starting capture..."

# Persist capture output for debugging (Task Scheduler doesn't always show stdout).
$LogDir = Join-Path $RepoRoot '.runtime\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir ("tv_capture_scheduled_" + (Get-Date -Format 'yyyyMMdd') + ".log")
Write-Host "[tv_capture_scheduled] LogFile=$LogFile"

# Run capture for current Gatekeeper slots (expects Chrome remote-debugging instance already running)
& $PythonExe (Join-Path 'tools' 'run_tv_capture_for_active_slots.py') *>> $LogFile

$rc = $LASTEXITCODE
Write-Host "[tv_capture_scheduled] Done rc=$rc"
exit $rc
