# Stops bot-related Python processes (dedupe/cleanup) on Windows.
# This is intentionally strict: it only targets known bot scripts.

$ErrorActionPreference = 'Stop'

$targets = @(
  # Match full paths and also plain filenames (catch .venv, Python314, any cwd)
  'ai_only_trader_loop.py',
  'entry_zone_watcher.py',
  'collage_ai_monitor.py',
  'run_tv_capture_for_active_slots.py',
  'tv_capture_batch.py',
  'gatekeeper_loop.py',
  'gatekeeper_update_slots.py',
  'promote_pending_slots.py'
)

function Stop-IfMatches([string]$cmdLine, [string]$needle) {
  if ($cmdLine -and $cmdLine.ToLower().Contains($needle.ToLower())) { return $true }
  return $false
}

$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'"
$stopped = 0

foreach ($p in $procs) {
  $cmd = $p.CommandLine
  if (-not $cmd) { continue }

  $match = $false
  foreach ($t in $targets) {
    if (Stop-IfMatches $cmd $t) { $match = $true; break }
  }

  if (-not $match) { continue }

  try {
    Write-Host "[stop_bot] Stopping PID=$($p.ProcessId) CMD=$cmd"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
    $stopped += 1
  } catch {
    Write-Host "[stop_bot] WARN: failed to stop PID=$($p.ProcessId): $($_.Exception.Message)"
  }
}

Write-Host "[stop_bot] Done. Stopped=$stopped"
