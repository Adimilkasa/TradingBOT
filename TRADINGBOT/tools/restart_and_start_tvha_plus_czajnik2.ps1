[CmdletBinding()]
param(
  [ValidateSet('DRY','LIVE')]
  [string]$Mode = 'DRY',

  [switch]$RestartWebhook,
  [switch]$RestartNgrok,
  [switch]$RestartCzajnik2,

  [int]$WebhookPort = 8000,

  # czajnik2 defaults (match portfolio rules)
  [int]$Czajnik2MaxPositions = 2,
  [int]$GlobalMaxPositions = 4,
  [double]$Czajnik2MarginPct = 0.25,
  [int]$Czajnik2Leverage = 5,
  [string]$Czajnik2Timeframe = '5m',
  [double]$Czajnik2PollSeconds = 30,
  [int]$Czajnik2AtrPeriod = 14,
  [double]$Czajnik2SlAtrMult = 1.0,
  [double]$Czajnik2TpAtrMult = 1.6,
  [double]$Czajnik2TrailingPct = 0.2,
  [string]$Czajnik2Symbols = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-PythonProcessesByCommandLineRegex {
  param([Parameter(Mandatory=$true)][string]$Regex)

  return @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -and ($_.CommandLine -match $Regex) })
}

function Stop-Processes {
  param([Parameter(Mandatory=$true)][object[]]$Processes)

  foreach ($p in $Processes) {
    try {
      Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
    } catch {
      Write-Host "[WARN] Failed to stop PID=$($p.ProcessId): $($_.Exception.Message)"
    }
  }
}

$ToolsDir = Resolve-Path $PSScriptRoot
$TradingBotDir = Resolve-Path (Join-Path $ToolsDir '..')
$RepoRoot = Resolve-Path (Join-Path $TradingBotDir '..')

$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $PythonExe)) {
  $PythonExe = 'python'
}

if ($Mode -eq 'LIVE') {
  $env:ENABLE_LIVE_TRADING = '1'
} else {
  $env:ENABLE_LIVE_TRADING = '0'
}

Write-Host "="*80
Write-Host "RESTART + START: TV_HA (webhook+ngrok) + CZAJNIK2"
Write-Host "="*80
Write-Host "RepoRoot:      $RepoRoot"
Write-Host "TradingBotDir: $TradingBotDir"
Write-Host "PythonExe:     $PythonExe"
Write-Host "Mode:          $Mode (ENABLE_LIVE_TRADING=$env:ENABLE_LIVE_TRADING)"
Write-Host ""

# 0) Disable legacy czajnik (BEAT slot runner)
$czajnikLegacyRegex = 'beat_ha_slot_runner\\.py|beat_ha_slot_runner\.py'
$legacyCz = @(Get-PythonProcessesByCommandLineRegex -Regex $czajnikLegacyRegex)
if ($legacyCz.Count -gt 0) {
  Write-Host "[0/2] Legacy czajnik detected: stopping $($legacyCz.Count) process(es)..." -ForegroundColor Yellow
  Stop-Processes -Processes $legacyCz
  Start-Sleep -Milliseconds 300
} else {
  Write-Host "[0/2] Legacy czajnik: not running." -ForegroundColor Green
}

# 1) Ensure webhook + ngrok
$tvhaStarter = Join-Path $ToolsDir 'start_tv_ha_with_ngrok.ps1'
if (-not (Test-Path $tvhaStarter)) {
  throw "Missing: $tvhaStarter"
}

Write-Host "[1/2] TV_HA webhook + ngrok..." -ForegroundColor Cyan
& $tvhaStarter -Mode $Mode -WebhookPort $WebhookPort -RestartWebhook:$RestartWebhook -RestartNgrok:$RestartNgrok

# 2) Restart/start czajnik2 loop
Write-Host "[2/2] czajnik2 loop..." -ForegroundColor Cyan

$czajnik2Regex = 'run_czajnik2\\.py|run_czajnik2\.py'
$czajnik2Procs = @(Get-PythonProcessesByCommandLineRegex -Regex $czajnik2Regex)

if ($RestartCzajnik2 -and $czajnik2Procs.Count -gt 0) {
  Write-Host "[czajnik2] Restart requested: stopping $($czajnik2Procs.Count) python process(es)..." -ForegroundColor Yellow
  Stop-Processes -Processes $czajnik2Procs
  Start-Sleep -Milliseconds 500
  $czajnik2Procs = @()
}

if ($czajnik2Procs.Count -gt 0) {
  Write-Host "[czajnik2] OK: already running." -ForegroundColor Green
} else {
  # Inherit env vars into the child process
  $env:CZAJNIK2_MAX_OPEN_POSITIONS = [string]$Czajnik2MaxPositions
  $env:GLOBAL_MAX_OPEN_POSITIONS = [string]$GlobalMaxPositions
  $env:CZAJNIK2_MARGIN_PCT = [string]$Czajnik2MarginPct
  $env:CZAJNIK2_LEVERAGE = [string]$Czajnik2Leverage
  $env:CZAJNIK2_TIMEFRAME = [string]$Czajnik2Timeframe
  $env:CZAJNIK2_POLL_SECONDS = [string]$Czajnik2PollSeconds
  $env:CZAJNIK2_ATR_PERIOD = [string]$Czajnik2AtrPeriod
  $env:CZAJNIK2_SL_ATR_MULT = [string]$Czajnik2SlAtrMult
  $env:CZAJNIK2_TP_ATR_MULT = [string]$Czajnik2TpAtrMult
  $env:CZAJNIK2_TRAILING_PCT = [string]$Czajnik2TrailingPct

  if (-not [string]::IsNullOrWhiteSpace($Czajnik2Symbols)) {
    $env:CZAJNIK2_SYMBOLS = [string]$Czajnik2Symbols
  }

  # Ensure czajnik2 is observable in LIVE mode (file logging + INFO).
  # We temporarily override env vars only for the Start-Process call.
  $prevDisableFileLogging = $env:TRADINGBOT_DISABLE_FILE_LOGGING
  $prevLogLevel = $env:TRADINGBOT_LOG_LEVEL
  $env:TRADINGBOT_DISABLE_FILE_LOGGING = '0'
  $env:TRADINGBOT_LOG_LEVEL = 'INFO'

  Write-Host "[czajnik2] Starting tools\\run_czajnik2.py ..." -ForegroundColor Cyan
  Start-Process -FilePath $PythonExe -ArgumentList @('-u','tools\\run_czajnik2.py') -WorkingDirectory $TradingBotDir | Out-Null

  # Restore parent environment (do not leak settings into the caller shell).
  if ($null -eq $prevDisableFileLogging) { Remove-Item Env:TRADINGBOT_DISABLE_FILE_LOGGING -ErrorAction SilentlyContinue } else { $env:TRADINGBOT_DISABLE_FILE_LOGGING = $prevDisableFileLogging }
  if ($null -eq $prevLogLevel) { Remove-Item Env:TRADINGBOT_LOG_LEVEL -ErrorAction SilentlyContinue } else { $env:TRADINGBOT_LOG_LEVEL = $prevLogLevel }

  Start-Sleep -Milliseconds 800
  $czajnik2Procs = @(Get-PythonProcessesByCommandLineRegex -Regex $czajnik2Regex)
  if ($czajnik2Procs.Count -gt 0) {
    Write-Host "[czajnik2] OK: started." -ForegroundColor Green
  } else {
    Write-Host "[czajnik2] WARN: could not confirm process start. Try manually: $PythonExe -u tools\\run_czajnik2.py" -ForegroundColor Yellow
  }
}

Write-Host ""
Write-Host "STATUS" -ForegroundColor Cyan
Get-NetTCPConnection -LocalPort $WebhookPort -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' } | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize
Get-NetTCPConnection -LocalPort 4040 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' } | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize

$finalCz = @(Get-PythonProcessesByCommandLineRegex -Regex $czajnik2Regex)
if ($finalCz.Count -gt 0) {
  Write-Host "[czajnik2] python processes:" -ForegroundColor Cyan
  $finalCz | Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine | Format-List
}

Write-Host "Done." -ForegroundColor Green
