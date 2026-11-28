<#
  Registers a daily Windows Task Scheduler job for the agent.

  Enable daily automation : powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -Time 06:30
  Verify only (no change) : powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -TestOnly
                            (registers a DISABLED throw-away task, checks it, removes it)
  Show current state      : powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -Status
  Remove                  : powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -Unregister

  Runs as the current user while logged on (no stored password). StartWhenAvailable catches up after a
  missed run (sleeping PC). MultipleInstances=IgnoreNew prevents overlapping runs (the agent also holds a lock file).
#>
param([string]$Time = "06:30", [switch]$Unregister, [switch]$TestOnly, [switch]$Status, [string]$TaskName = "DataIntelligenceAgent-Daily")

if ($Status) {
  $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if (-not $t) { Write-Host "Task '$TaskName' is NOT registered."; exit 1 }
  $i = Get-ScheduledTaskInfo -TaskName $TaskName
  "{0}: state={1} next run={2} last run={3} last result={4}" -f $TaskName, $t.State, $i.NextRunTime, $i.LastRunTime, $i.LastTaskResult
  exit 0
}
if ($Unregister) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
  Write-Host "Removed task $TaskName"; exit 0
}
if ($TestOnly) { $TaskName = "DIA-InstallTest-" + [guid]::NewGuid().ToString("N").Substring(0, 6) }

$Wrapper = Join-Path $PSScriptRoot "run_daily.ps1"
if (-not (Test-Path $Wrapper)) { Write-Error "run_daily.ps1 not found next to this script"; exit 2 }
$action  = New-ScheduledTaskAction -Execute "powershell.exe" `
           -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$Wrapper`"" -WorkingDirectory (Split-Path $PSScriptRoot)
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 15)
if ($TestOnly) { $settings.Enabled = $false }
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
  -Description "Daily GitHub discovery for data professionals (Data-Intelligence-Agent)" -Force | Out-Null

$t = Get-ScheduledTask -TaskName $TaskName
$checks = [ordered]@{
  "registered"                     = [bool]$t
  "daily trigger at $Time"         = ($t.Triggers[0].CimClass.CimClassName -eq "MSFT_TaskDailyTrigger" -and $t.Triggers[0].StartBoundary -like "*T$($Time):00*")
  "no overlapping instances"       = ($t.Settings.MultipleInstances -eq "IgnoreNew")
  "catches up after missed run"    = [bool]$t.Settings.StartWhenAvailable
  "runs the wrapper script"        = ($t.Actions[0].Arguments -like "*run_daily.ps1*")
  "working directory is the project" = ($t.Actions[0].WorkingDirectory -eq (Split-Path $PSScriptRoot))
}
$checks.GetEnumerator() | ForEach-Object { "{0,-36} {1}" -f $_.Key, $(if ($_.Value) { "OK" } else { "FAIL" }) }
$ok = -not ($checks.Values -contains $false)
if ($TestOnly) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
  Write-Host "TestOnly: throw-away task removed. Nothing is scheduled."
  exit $(if ($ok) { 0 } else { 1 })
}
Write-Host "Registered '$TaskName' daily at $Time. Test it now with:  Start-ScheduledTask -TaskName $TaskName"
exit $(if ($ok) { 0 } else { 1 })
