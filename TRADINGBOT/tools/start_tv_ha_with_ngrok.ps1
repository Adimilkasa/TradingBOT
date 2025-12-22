[CmdletBinding()]
param(
  [ValidateSet('DRY','LIVE')]
  [string]$Mode = 'DRY',

  # If set, stops and starts the webhook even if it looks running
  [switch]$RestartWebhook,

  # If set, stops and starts ngrok even if it looks running
  [switch]$RestartNgrok,

  [string]$WebhookHost = '127.0.0.1',
  [int]$WebhookPort = 8000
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

function Wait-ForPortListen {
  param(
    [Parameter(Mandatory=$true)][int]$Port,
    [int]$TimeoutSeconds = 15
  )

  $deadline = (Get-Date).AddSeconds([Math]::Max(3, $TimeoutSeconds))
  while ((Get-Date) -lt $deadline) {
    $c = @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' })
    if ($c.Count -gt 0) { return $true }
    Start-Sleep -Milliseconds 250
  }
  return $false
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
Write-Host "START TV_HA + WEBHOOK + NGROK"
Write-Host "="*80
Write-Host "RepoRoot:      $RepoRoot"
Write-Host "TradingBotDir: $TradingBotDir"
Write-Host "PythonExe:     $PythonExe"
Write-Host "Mode:          $Mode (ENABLE_LIVE_TRADING=$env:ENABLE_LIVE_TRADING)"
Write-Host "Webhook:       http://${WebhookHost}:${WebhookPort}"
Write-Host "TV_HA endpoint: POST http://${WebhookHost}:${WebhookPort}/tv-ha-webhook"
Write-Host ""

# --- Webhook ---
$webhookRegex = 'tv_webhook\\.py|tv_webhook\.py'
$webhookProcs = @(Get-PythonProcessesByCommandLineRegex -Regex $webhookRegex)
$portListen = @(Get-NetTCPConnection -LocalPort $WebhookPort -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' })

if ($RestartWebhook) {
  if ($webhookProcs.Count -gt 0) {
    Write-Host "[webhook] Restart requested: stopping $($webhookProcs.Count) python process(es)..." -ForegroundColor Yellow
    Stop-Processes -Processes $webhookProcs
    Start-Sleep -Milliseconds 400
  }
  $webhookProcs = @()
  $portListen = @()
}

if ($webhookProcs.Count -gt 0 -and $portListen.Count -gt 0) {
  Write-Host "[webhook] OK: already running and listening on port $WebhookPort." -ForegroundColor Green
} else {
  if ($webhookProcs.Count -gt 0 -and $portListen.Count -eq 0) {
    Write-Host "[webhook] WARN: python process exists but port $WebhookPort is not listening; restarting..." -ForegroundColor Yellow
    Stop-Processes -Processes $webhookProcs
    Start-Sleep -Milliseconds 400
  }

  Write-Host "[webhook] Starting tv_webhook.py..." -ForegroundColor Cyan
  Start-Process -FilePath $PythonExe -ArgumentList @('-u','tv_webhook.py') -WorkingDirectory $TradingBotDir | Out-Null

  if (-not (Wait-ForPortListen -Port $WebhookPort -TimeoutSeconds 20)) {
    Write-Host "[webhook] ERROR: port $WebhookPort did not start listening in time." -ForegroundColor Red
    Write-Host "         Check logs / console output by running:  $PythonExe -u tv_webhook.py  from $TradingBotDir" -ForegroundColor Red
    exit 2
  }

  Write-Host "[webhook] OK: listening on port $WebhookPort." -ForegroundColor Green
}

# --- Ngrok ---
$ngrok = Get-Command ngrok -ErrorAction SilentlyContinue
$ngrokPath = $null
if ($ngrok) {
  $ngrokPath = $ngrok.Source
} else {
  $runningNgrok = Get-Process ngrok -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($runningNgrok -and $runningNgrok.Path) {
    $ngrokPath = $runningNgrok.Path
  }
}

if (-not $ngrokPath) {
  Write-Host "[ngrok] WARN: 'ngrok' not found in PATH. If you already started ngrok manually, this is fine." -ForegroundColor Yellow
} else {
  $ngrokProcs = @(Get-Process ngrok -ErrorAction SilentlyContinue)

  if ($RestartNgrok -and $ngrokProcs.Count -gt 0) {
    Write-Host "[ngrok] Restart requested: stopping $($ngrokProcs.Count) ngrok process(es)..." -ForegroundColor Yellow
    foreach ($p in $ngrokProcs) {
      try { Stop-Process -Id $p.Id -Force -ErrorAction Stop } catch {}
    }
    Start-Sleep -Milliseconds 400
    $ngrokProcs = @()
  }

  if ($ngrokProcs.Count -gt 0) {
    Write-Host "[ngrok] OK: already running (PID=$($ngrokProcs[0].Id))." -ForegroundColor Green
  } else {
    Write-Host "[ngrok] Starting: ngrok http $WebhookPort" -ForegroundColor Cyan
    Start-Process -FilePath $ngrokPath -ArgumentList @('http', "$WebhookPort") -WorkingDirectory $TradingBotDir | Out-Null
    Start-Sleep -Milliseconds 800
    $ngrokProcs = @(Get-Process ngrok -ErrorAction SilentlyContinue)
    if ($ngrokProcs.Count -gt 0) {
      Write-Host "[ngrok] OK: started (PID=$($ngrokProcs[0].Id))." -ForegroundColor Green
    } else {
      Write-Host "[ngrok] WARN: ngrok did not appear as a running process. Start it manually: ngrok http $WebhookPort" -ForegroundColor Yellow
    }
  }
}

Write-Host ""
Write-Host "STATUS" -ForegroundColor Cyan
Get-NetTCPConnection -LocalPort $WebhookPort -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' } | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize
Get-NetTCPConnection -LocalPort 4040 -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Listen' } | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize

$finalWebhookProcs = @(Get-PythonProcessesByCommandLineRegex -Regex $webhookRegex)
if ($finalWebhookProcs.Count -gt 0) {
  Write-Host "[webhook] python processes:" -ForegroundColor Cyan
  $finalWebhookProcs | Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine | Format-List
}

Write-Host "Done." -ForegroundColor Green
