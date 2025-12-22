# Shows whether key automation pieces are running.

$ErrorActionPreference = 'Continue'

Write-Host "=== Task Scheduler (capture) ==="
try {
  Get-ScheduledTask | Where-Object { $_.TaskName -eq 'TRADINGBOT_TV_CAPTURE_10MIN' } | Select-Object TaskName,State | Format-Table -AutoSize
  Get-ScheduledTaskInfo -TaskName 'TRADINGBOT_TV_CAPTURE_10MIN' | Select-Object LastRunTime,LastTaskResult,NextRunTime,NumberOfMissedRuns | Format-List
} catch {
  Write-Host "(could not read scheduled task: $($_.Exception.Message))"
}

Write-Host "=== Chrome remote debug (9222) ==="
try {
  Get-NetTCPConnection -LocalPort 9222 -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize
} catch {
  Write-Host "(Get-NetTCPConnection unavailable)"
}

Write-Host "=== Bot processes (python) ==="
try {
  Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object {
      $_.CommandLine -and (
        $_.CommandLine -like '*ai_only_trader_loop.py*' -or
        $_.CommandLine -like '*entry_zone_watcher.py*' -or
        $_.CommandLine -like '*gatekeeper_loop.py*'
      )
    } |
    Select-Object ProcessId,Name,CommandLine |
    Format-List
} catch {
  Write-Host "(could not enumerate python processes)"
}
