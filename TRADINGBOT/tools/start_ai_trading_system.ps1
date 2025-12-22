param(
  [switch]$Live,
  [switch]$Commentary,
  [switch]$AllowBothDirections,
  [string]$AiSymbols,
  [string]$AiTimeframeOverrides,
  [int]$TacticalBriefHardMaxAgeMinutes = 0,
  [switch]$SkipBriefRefresh,
  [switch]$SkipSelfCheck,
  [switch]$SkipLeverageCheck,
  [switch]$SkipGatekeeper,
  [switch]$CleanStart,
  [switch]$Status,
  [int]$CollageIntervalMinutes = 10,
  [int]$GatekeeperIntervalMinutes = 10,
  [int]$PriceIntervalSeconds = 30
)

$ErrorActionPreference = 'Stop'

function Get-ProcessesLike {
  param(
    [Parameter(Mandatory=$true)][string[]]$Patterns,
    [string[]]$Names = @('python.exe','powershell.exe'),
    [string]$ExecutablePathEquals = $null
  )
  return Get-CimInstance Win32_Process | Where-Object {
    $cl = $_.CommandLine
    $cl -and ($Names -contains $_.Name) -and (($Patterns | Where-Object { $cl -like $_ }) | Measure-Object).Count -gt 0 -and (
      [string]::IsNullOrWhiteSpace($ExecutablePathEquals) -or $_.ExecutablePath -eq $ExecutablePathEquals
    )
  }
}

function Test-AnyProcessRunningLike {
  param(
    [Parameter(Mandatory=$true)][string[]]$Patterns,
    [string[]]$Names = @('python.exe','powershell.exe'),
    [string]$ExecutablePathEquals = $null
  )
  return (Get-ProcessesLike -Patterns $Patterns -Names $Names -ExecutablePathEquals $ExecutablePathEquals | Measure-Object).Count -gt 0
}

function Stop-ProcessesLike {
  param(
    [Parameter(Mandatory=$true)][string[]]$Patterns,
    [string[]]$Names = @('python.exe','powershell.exe'),
    [string]$ExecutablePathEquals = $null,
    [int]$WaitSeconds = 10
  )
  $matches = @(Get-ProcessesLike -Patterns $Patterns -Names $Names -ExecutablePathEquals $ExecutablePathEquals)
  if ($matches.Count -eq 0) { return 0 }

  foreach ($p in $matches) {
    try {
      Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
    } catch {
      Write-Host "[CLEAN] Failed to stop PID=$($p.ProcessId): $($_.Exception.Message)"
    }
  }

  $deadline = (Get-Date).AddSeconds($WaitSeconds)
  while ((Get-Date) -lt $deadline) {
    $left = @((Get-ProcessesLike -Patterns $Patterns -Names $Names -ExecutablePathEquals $ExecutablePathEquals))
    if ($left.Count -eq 0) { break }
    Start-Sleep -Milliseconds 250
  }
  return $matches.Count
}

function Use-TempEnv {
  param(
    [Parameter(Mandatory=$true)][hashtable]$Values,
    [Parameter(Mandatory=$true)][scriptblock]$Block
  )

  $old = @{}
  foreach ($k in $Values.Keys) {
    $old[$k] = [Environment]::GetEnvironmentVariable($k, 'Process')
    [Environment]::SetEnvironmentVariable($k, [string]$Values[$k], 'Process')
  }
  try {
    & $Block
  } finally {
    foreach ($k in $Values.Keys) {
      [Environment]::SetEnvironmentVariable($k, $old[$k], 'Process')
    }
  }
}

function Get-ActiveSlotSymbols {
  $slotsPath = Join-Path $TradingBotDir "active_slots.json"
  if (-not (Test-Path $slotsPath)) { return $null }
  try {
    $data = Get-Content -Raw -Path $slotsPath | ConvertFrom-Json
    $a = $data.slots.A.symbol
    $b = $data.slots.B.symbol
    if ($a -and $b) {
      return @([string]$a, [string]$b)
    }
    return $null
  } catch {
    return $null
  }
}

function Show-ComponentStatus {
  param(
    [Parameter(Mandatory=$true)][string]$PythonExePath
  )

  $components = @(
    @{ Name = 'gatekeeper_loop'; Patterns = @('*run_gatekeeper_loop.ps1*'); Names = @('powershell.exe') },
    @{ Name = 'price_monitor'; Patterns = @('*price_monitor_30s.py*'); Names = @('python.exe') },
    @{ Name = 'entry_watcher'; Patterns = @('*entry_zone_watcher.py*'); Names = @('python.exe') },
    @{ Name = 'ai_only_loop'; Patterns = @('*ai_only_trader_loop.py*'); Names = @('python.exe') },
    @{ Name = 'tv_capture_batch'; Patterns = @('*tv_capture_batch.py*'); Names = @('python.exe') },
    @{ Name = 'tv_collage_loop'; Patterns = @('*run_tv_collage_task.ps1*'); Names = @('powershell.exe') }
  )

  Write-Host "="*80
  Write-Host "STATUS (logical instances)"
  Write-Host "="*80
  Write-Host "Note: on Windows, '.venv\\Scripts\\python.exe' may spawn a child system python.exe, so you can see 2 python.exe processes per ONE logical component."
  Write-Host ""

  foreach ($c in $components) {
    $patterns = $c.Patterns
    $names = $c.Names
    $all = @(
      Get-CimInstance Win32_Process |
        Where-Object {
          $cl = $_.CommandLine
          $cl -and ($names -contains $_.Name) -and (($patterns | Where-Object { $cl -like $_ }) | Measure-Object).Count -gt 0
        }
    )

    $stub = @(
      $all | Where-Object { $_.Name -eq 'python.exe' -and $_.ExecutablePath -eq $PythonExePath }
    )

    $stubCount = $stub.Count
    $allCount = $all.Count

    $pids = @($stub | Select-Object -ExpandProperty ProcessId)
    $pidText = if ($pids.Count -gt 0) { (" PIDs=" + ($pids -join ',')) } else { "" }
    Write-Host ("- {0,-14} stub={1} total={2}{3}" -f $c.Name, $stubCount, $allCount, $pidText)
  }

  Write-Host "="*80
}

function Wait-ForFreshTvScreen {
  param(
    [int]$TimeoutSeconds = 120,
    [int]$PollSeconds = 5
  )

  $deadline = (Get-Date).AddSeconds([Math]::Max(5, $TimeoutSeconds))
  $screenJson = Join-Path $TradingBotDir 'ai_tv_screen.json'
  $start = Get-Date

  while ((Get-Date) -lt $deadline) {
    try {
      if (Test-Path $screenJson) {
        $meta = Get-Content -Raw -Path $screenJson | ConvertFrom-Json
        $rel = $meta.path
        if ($rel) {
          if ([System.IO.Path]::IsPathRooted([string]$rel)) {
            $p = [string]$rel
          } else {
            $p = (Join-Path $TradingBotDir [string]$rel)
          }
          if (Test-Path $p) {
            $imgTime = (Get-Item $p).LastWriteTime
            if ($imgTime -gt $start) {
              return $true
            }
          }
        }
      }
    } catch {
      # ignore and keep waiting
    }
    Start-Sleep -Seconds ([Math]::Max(1, $PollSeconds))
  }
  return $false
}

$TradingBotDir = (Resolve-Path (Join-Path $PSScriptRoot ".."))
$RepoRoot = (Resolve-Path (Join-Path $TradingBotDir ".."))
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
  throw "Python venv not found at: $PythonExe"
}

Write-Host "="*80
Write-Host "START AI TRADING SYSTEM"
Write-Host "="*80
Write-Host "RepoRoot: $RepoRoot"
Write-Host "TradingBotDir: $TradingBotDir"
Write-Host "Python: $PythonExe"
Write-Host ("Mode: " + ($(if ($Live) { "LIVE (REAL ORDERS)" } else { "DRY-RUN" })))
Write-Host "Trigger: AI-ONLY (screenshots)"

$commentaryOn = ($Commentary -or $Live)
Write-Host ("AI Commentary: " + ($(if ($commentaryOn) { "ON" } else { "OFF" })))

# Default: try both directions to avoid NEUTRAL bias blocking range setups.
# You can still force OFF via: -AllowBothDirections:$false
if (-not $PSBoundParameters.ContainsKey('AllowBothDirections')) {
  $AllowBothDirections = $true
}
Write-Host ("AI AllowBothDirections: " + ($(if ($AllowBothDirections) { "ON" } else { "OFF" })))

# Default: match the 4-tile collage capture (2 symbols x 2 TF).
# Prefer Gatekeeper-selected active slots if available.
if (-not $PSBoundParameters.ContainsKey('AiSymbols')) {
  $slotSyms = Get-ActiveSlotSymbols
  if ($slotSyms -and $slotSyms.Count -ge 2) {
    $AiSymbols = ($slotSyms -join ',')
  } else {
    $AiSymbols = 'DOGE/USDT,SUI/USDT'
  }
}
Write-Host ("AI Symbols: " + $AiSymbols)

# Default: trade selected symbols on 5m (collage provides 15m context).
if (-not $PSBoundParameters.ContainsKey('AiTimeframeOverrides')) {
  $pairs = @()
  foreach ($s in ($AiSymbols -split ',')) {
    $sym = $s.Trim()
    if ($sym) { $pairs += ("$sym=5m") }
  }
  if ($pairs.Count -gt 0) {
    $AiTimeframeOverrides = ($pairs -join ',')
  } else {
    $AiTimeframeOverrides = 'DOGE/USDT=5m,SUI/USDT=5m'
  }
}
if (-not [string]::IsNullOrWhiteSpace($AiTimeframeOverrides)) {
  Write-Host ("AI TimeframeOverrides: " + $AiTimeframeOverrides)
} else {
  Write-Host "AI TimeframeOverrides: OFF"
}

  # Default: in LIVE mode, force refresh if tactical brief is older than 15 minutes.
  if ($Live -and (-not $PSBoundParameters.ContainsKey('TacticalBriefHardMaxAgeMinutes'))) {
    $TacticalBriefHardMaxAgeMinutes = 15
  }
  Write-Host ("TacticalBriefHardMaxAgeMinutes: " + $TacticalBriefHardMaxAgeMinutes)
Write-Host ""

if ($Status) {
  Show-ComponentStatus -PythonExePath $PythonExe
  return
}

if ($Live -and (-not $PSBoundParameters.ContainsKey('CleanStart'))) {
  # In LIVE mode we *prefer* a clean start to avoid duplicates.
  # But if the system is already running, do NOT auto-kill it.
  $alreadyRunning = Test-AnyProcessRunningLike -Patterns @(
    '*price_monitor_30s.py*',
    '*entry_zone_watcher.py*',
    '*tv_capture_batch.py*',
    '*ai_only_trader_loop.py*',
    '*run_tv_collage_task.ps1*'
  ) -Names @('python.exe','powershell.exe')

  if ($alreadyRunning) {
    $CleanStart = $false
    Write-Host "[LIVE] Detected running components: CleanStart defaulted to OFF (won't interrupt a running bot)."
    Write-Host "       If you really want a full restart, rerun with -CleanStart."
  } else {
    $CleanStart = $true
  }
}

if ($CleanStart) {
  Write-Host "[CLEAN] Stopping any existing bot components (to avoid duplicates)..."
  $killed = Stop-ProcessesLike -Patterns @(
    '*run_gatekeeper_loop.ps1*',
    '*price_monitor_30s.py*',
    '*entry_zone_watcher.py*',
    '*tv_capture_batch.py*',
    '*ai_only_trader_loop.py*',
    '*run_tv_collage_task.ps1*'
  ) -Names @('python.exe','powershell.exe')
  Write-Host "[CLEAN] Stopped: $killed process(es)."
  Write-Host ""
}

# 0) Start Gatekeeper loop (updates active_slots.json from Bybit Universe)
if (-not $SkipGatekeeper) {
  if (Test-AnyProcessRunningLike -Patterns @('*run_gatekeeper_loop.ps1*') -Names @('powershell.exe')) {
    Write-Host "[0/5] Gatekeeper loop already running - SKIPPED."
  } else {
    Start-Process -WindowStyle Minimized -WorkingDirectory $TradingBotDir -FilePath "powershell.exe" -ArgumentList @(
      '-NoProfile',
      '-ExecutionPolicy', 'Bypass',
      '-File',
      '.\\tools\\run_gatekeeper_loop.ps1',
      '-IntervalMinutes', [string]$GatekeeperIntervalMinutes
    ) | Out-Null
    Write-Host "[0/5] Gatekeeper loop started (every ${GatekeeperIntervalMinutes}m)."
  }
} else {
  Write-Host "[0/5] Gatekeeper loop - SKIPPED (SkipGatekeeper)."
}

# 1) Start price monitor
  if (Test-AnyProcessRunningLike -Patterns @('*price_monitor_30s.py*') -Names @('python.exe') -ExecutablePathEquals $PythonExe) {
  Write-Host "[1/5] Price monitor already running - SKIPPED."
} else {
  Use-TempEnv -Values @{
    'PRICE_MONITOR_INTERVAL_SECONDS' = $PriceIntervalSeconds
    'POSITION_MONITOR_POLL_SECONDS'  = 30
    'TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES' = [string]$TacticalBriefHardMaxAgeMinutes
  } -Block {
    Start-Process -WindowStyle Minimized -WorkingDirectory $TradingBotDir -FilePath $PythonExe -ArgumentList @(
      '.\\tools\\price_monitor_30s.py'
    ) | Out-Null
  }
  Write-Host "[1/5] Price monitor started (every ${PriceIntervalSeconds}s)."
}

# 1b) Start entry-zone watcher (consumes queued entries)
  if (Test-AnyProcessRunningLike -Patterns @('*entry_zone_watcher.py*') -Names @('python.exe') -ExecutablePathEquals $PythonExe) {
  Write-Host "[1b/5] Entry watcher already running - SKIPPED."
} else {
  Use-TempEnv -Values @{
    'ENABLE_LIVE_TRADING' = ($(if ($Live) { '1' } else { '0' }))
    # Default polling cadence for virtual limit/zone entries
    'ENTRY_WATCHER_POLL_SECONDS' = '5'
    'TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES' = [string]$TacticalBriefHardMaxAgeMinutes
  } -Block {
    Start-Process -WindowStyle Minimized -WorkingDirectory $TradingBotDir -FilePath $PythonExe -ArgumentList @(
      '.\\tools\\entry_zone_watcher.py'
    ) | Out-Null
  }
  Write-Host "[1b/5] Entry watcher started (queued entries)."
}

# 2) Start TradingView collage capture loop (every N minutes)
$collageLoopCmd = @(
  "Set-Location '$TradingBotDir';",
  "while (`$true) {",
  "  try { & '$TradingBotDir\tools\run_tv_collage_task.ps1' -IntervalMinutes $CollageIntervalMinutes } catch { Write-Host ('[COLLAGE] ' + `$_.Exception.Message) }",
  "  Start-Sleep -Seconds ($CollageIntervalMinutes * 60)",
  "}"
) -join " "

if (Test-AnyProcessRunningLike -Patterns @('*run_tv_collage_task.ps1*') -Names @('powershell.exe')) {
  Write-Host "[2/5] TradingView collage loop already running - SKIPPED."
} else {
  Start-Process -WindowStyle Minimized -FilePath "powershell.exe" -ArgumentList @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-Command", $collageLoopCmd
  ) | Out-Null
  Write-Host "[2/5] TradingView collage loop started (every ${CollageIntervalMinutes} min)."
}

# 3) Refresh strategic briefs (Vision) so executor can trade all symbols
if (-not $SkipBriefRefresh) {
  # Option B: avoid blocking LIVE startup on the strict 5m framing heuristic.
  if ($Live -and (-not $env:VISION_5M_STRICT_SCREENSHOT)) {
    $env:VISION_5M_STRICT_SCREENSHOT = '0'
  }

  # LIVE: give the collage loop a moment to produce a fresh frame before we generate briefs.
  if ($Live) {
    $fresh = Wait-ForFreshTvScreen -TimeoutSeconds 120 -PollSeconds 5
    if (-not $fresh) {
      Write-Host "[TV] Warning: no fresh ai_tv_screen.json update detected yet; continuing with available screenshots."
    }
  }

  Push-Location $TradingBotDir
  try {
    # If commentary is enabled, force refresh so the latest prompt/language is applied immediately.
    if ($Commentary -or $Live) {
      $env:BRIEF_FORCE_REFRESH = '1'
    }

    # Per-symbol tactical timeframe for briefs (e.g., SUI=5m).
    if (-not [string]::IsNullOrWhiteSpace($AiTimeframeOverrides)) {
      $env:BRIEF_TACTICAL_TIMEFRAME_OVERRIDES = $AiTimeframeOverrides
    }

    if ($TacticalBriefHardMaxAgeMinutes -gt 0) {
      $env:TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES = [string]$TacticalBriefHardMaxAgeMinutes
    }

    # Limit refresh to the symbols we actually trade.
    if (-not [string]::IsNullOrWhiteSpace($AiSymbols)) {
      $env:BRIEF_SYMBOLS = $AiSymbols
    }

    # Default tactical timeframe for briefs; single-symbol mode generally prefers 5m.
    if (-not [string]::IsNullOrWhiteSpace($AiSymbols)) {
      $env:BRIEF_TACTICAL_TIMEFRAME_DEFAULT = '5m'
    }

    & $PythonExe .\tools\refresh_strategic_briefs.py
    if ($Commentary -or $Live) {
      Remove-Item Env:BRIEF_FORCE_REFRESH -ErrorAction SilentlyContinue
    }
    Remove-Item Env:BRIEF_TACTICAL_TIMEFRAME_OVERRIDES -ErrorAction SilentlyContinue
    Remove-Item Env:TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES -ErrorAction SilentlyContinue
    Remove-Item Env:BRIEF_SYMBOLS -ErrorAction SilentlyContinue
    Remove-Item Env:BRIEF_TACTICAL_TIMEFRAME_DEFAULT -ErrorAction SilentlyContinue
    $briefExit = $LASTEXITCODE
  } finally {
    Pop-Location
  }

  if ($briefExit -ne 0) {
    Write-Host "[3/5] Strategic brief refresh: FAIL (exit=$briefExit)"
    if ($Live) {
      throw "LIVE start blocked: strategic briefs are missing. Fix screenshots / OpenAI and rerun."
    }
  } else {
    Write-Host "[3/5] Strategic brief refresh: OK"
  }
} else {
  Write-Host "[3/5] Strategic brief refresh: SKIPPED"
}

# 4) Self-check (runs once, prints OK/FAIL)
if (-not $SkipSelfCheck) {
  Push-Location $TradingBotDir
  try {
    Use-TempEnv -Values @{
      'ENABLE_LIVE_TRADING' = ($(if ($Live) { '1' } else { '0' }))
      'TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES' = [string]$TacticalBriefHardMaxAgeMinutes
    } -Block {
      & $PythonExe .\tools\ai_system_selfcheck.py
    }
  } finally {
    Pop-Location
  }
  Write-Host "[4/5] Self-check executed."
} else {
  Write-Host "[4/5] Self-check: SKIPPED"
}

# 4b) Bybit leverage check (safe, no orders)
# Only required for LIVE mode; executor will still attempt set_leverage per trade.
if ($Live -and (-not $SkipLeverageCheck)) {
  Push-Location $TradingBotDir
  try {
    # Keep leverage check fast and relevant: only check the symbols we actually trade.
    if (-not [string]::IsNullOrWhiteSpace($AiSymbols)) {
      $levSyms = @(
        ($AiSymbols -split ',') |
          ForEach-Object { $_.Trim() } |
          Where-Object { $_ } |
          ForEach-Object {
            if ($_ -like '*:*') { $_ } else { "$_:USDT" }
          }
      )
      if ($levSyms.Count -gt 0) {
        $env:LEVERAGE_CHECK_SYMBOLS = ($levSyms -join ',')
      }
    }

    # Avoid blocking startup for too long on network hiccups.
    if (-not $env:LEVERAGE_CHECK_TIMEOUT_SECONDS) {
      $env:LEVERAGE_CHECK_TIMEOUT_SECONDS = '10'
    }

    & $PythonExe .\tools\bybit_leverage_check.py
    $levExit = $LASTEXITCODE
  } finally {
    Remove-Item Env:LEVERAGE_CHECK_SYMBOLS -ErrorAction SilentlyContinue
    Remove-Item Env:LEVERAGE_CHECK_TIMEOUT_SECONDS -ErrorAction SilentlyContinue
    Pop-Location
  }

  if ($levExit -ne 0) {
    Write-Host "[4b/5] Leverage check: FAIL (exit=$levExit)"
    if ($Live) {
      throw "LIVE start blocked: leverage check failed."
    }
  } else {
    Write-Host "[4b/5] Leverage check: OK"
  }
} else {
  Write-Host "[4b/5] Leverage check: SKIPPED"
}

# 5) Start AI-only loop
if (Test-AnyProcessRunningLike -Patterns @('*ai_only_trader_loop.py*') -Names @('python.exe') -ExecutablePathEquals $PythonExe) {
  Write-Host "[5/5] AI-only loop already running - SKIPPED."
} else {
  $aiCommentary = ($(if ($Commentary -or $Live) { '1' } else { '0' }))
  $allowBoth = ($(if ($AllowBothDirections) { '1' } else { '0' }))
  $tfOverrides = $AiTimeframeOverrides
  Use-TempEnv -Values @{
    'ENABLE_LIVE_TRADING' = ($(if ($Live) { '1' } else { '0' }))
    # Option B: avoid blocking on strict 5m framing inside Vision context building.
    'VISION_5M_STRICT_SCREENSHOT' = ($(if ($Live) { '0' } else { ($(if ($env:VISION_5M_STRICT_SCREENSHOT) { $env:VISION_5M_STRICT_SCREENSHOT } else { '1' })) }))
    'AI_ONLY_MODE'        = '1'
    'AI_COMMENTARY_ENABLED' = $aiCommentary
    'AI_ALLOW_BOTH_DIRECTIONS' = $allowBoth
    'AI_SYMBOLS' = $AiSymbols
    'AI_TIMEFRAME' = '5m'
    'AI_TIMEFRAME_OVERRIDES' = $tfOverrides
    # Practical execution defaults (AI can override per-trade)
    'AI_MAX_CHASE_PCT' = '0.35'
    'ENTRY_MAX_WAIT_MINUTES' = '30'
    'AI_DECISION_INTERVAL_SECONDS' = '60'
    'TACTICAL_BRIEF_HARD_MAX_AGE_MINUTES' = [string]$TacticalBriefHardMaxAgeMinutes
  } -Block {
    Start-Process -WindowStyle Normal -WorkingDirectory $TradingBotDir -FilePath $PythonExe -ArgumentList @(
      '.\\tools\\ai_only_trader_loop.py'
    ) | Out-Null
  }

  Write-Host "[5/5] AI-only loop started (screenshots-based)."
}

Write-Host ""
Write-Host "NEXT:"
Write-Host "- Keep TradingView charts open/logged-in so screenshots refresh"
Write-Host ""
Write-Host "NOTE:"
Write-Host "- To enable REAL orders: run with -Live" 
Write-Host "- To enable decision justifications log: add -Commentary (LIVE enables it by default)"
Write-Host "  Log file: logs\\market_commentary_YYYYMMDD.log"
