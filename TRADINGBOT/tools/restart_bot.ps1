param(
  [ValidateSet('DRY','LIVE')]
  [string]$Mode = 'DRY'
)

# Restart key bot processes on Windows.
# - Stops duplicates by CommandLine match
# - Starts exactly one watcher + one loop

$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path (Join-Path $ScriptDir '..')
Set-Location $RepoRoot

# Pick ONE interpreter for everything. Override with BOT_PYTHON if you want.
$PythonExe = $env:BOT_PYTHON
if (-not $PythonExe) {
  $PythonExe = Join-Path $env:LocalAppData 'Programs\Python\Python314\python.exe'
}
if (-not (Test-Path $PythonExe)) {
  $PythonExe = 'python'
}

if ($Mode -eq 'LIVE') {
  $env:ENABLE_LIVE_TRADING = '1'
} else {
  $env:ENABLE_LIVE_TRADING = '0'
}

Write-Host "[restart_bot] RepoRoot=$RepoRoot"
Write-Host "[restart_bot] Mode=$Mode | ENABLE_LIVE_TRADING=$env:ENABLE_LIVE_TRADING"
Write-Host "[restart_bot] PythonExe=$PythonExe"

function Stop-PythonByCommandLineLike([string]$pattern) {
  $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like $pattern }

  foreach ($p in $procs) {
    try {
      Write-Host "[restart_bot] Stopping PID=$($p.ProcessId) CMD=$($p.CommandLine)"
      Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
    } catch {
      Write-Host "[restart_bot] WARN: failed to stop PID=$($p.ProcessId): $($_.Exception.Message)"
    }
  }
}

# Stop running instances (match both \ and / variants)
Stop-PythonByCommandLineLike '*tools\\ai_only_trader_loop.py*'
Stop-PythonByCommandLineLike '*tools/ai_only_trader_loop.py*'
Stop-PythonByCommandLineLike '*tools\\entry_zone_watcher.py*'
Stop-PythonByCommandLineLike '*tools/entry_zone_watcher.py*'
Stop-PythonByCommandLineLike '*tools\\collage_ai_monitor.py*'
Stop-PythonByCommandLineLike '*tools/collage_ai_monitor.py*'
Stop-PythonByCommandLineLike '*gatekeeper_loop.py*'
Stop-PythonByCommandLineLike '*tools\\gatekeeper_loop.py*'
Stop-PythonByCommandLineLike '*tools/gatekeeper_loop.py*'

Start-Sleep -Seconds 1

Write-Host "[restart_bot] Starting entry watcher..."
Start-Process -FilePath $PythonExe -ArgumentList @('tools\entry_zone_watcher.py') -WorkingDirectory $RepoRoot | Out-Null

Start-Sleep -Seconds 1

Write-Host "[restart_bot] Starting AI loop..."
Start-Process -FilePath $PythonExe -ArgumentList @('tools\ai_only_trader_loop.py') -WorkingDirectory $RepoRoot | Out-Null

Start-Sleep -Seconds 1

Write-Host "[restart_bot] Starting Gatekeeper loop..."
Start-Process -FilePath $PythonExe -ArgumentList @('tools\gatekeeper_loop.py') -WorkingDirectory $RepoRoot | Out-Null

Write-Host "[restart_bot] Done."
