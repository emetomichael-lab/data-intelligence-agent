<#
  Wrapper used by Windows Task Scheduler (or run by hand).
  - Works from any working directory
  - Never prints or stores the GitHub token (read from the user environment or configuration\.env)
  - Appends wrapper-level output to logs\scheduler.log; agent logging is in logs\agent.log
  - Exit code is passed through so Task Scheduler's "Last Run Result" shows failures
  - On failure: logs\ALERT.txt exists (written by the agent) and a best-effort desktop notification is shown
#>
param([string[]]$AgentArgs = @())

$Root = Split-Path -Parent $PSScriptRoot
$Log  = Join-Path $Root "logs\scheduler.log"
New-Item -ItemType Directory -Force (Join-Path $Root "logs") | Out-Null

function Scrub([string]$s) { $s -replace 'gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}', '[REDACTED]' }

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { $python = (Get-Command py -ErrorAction SilentlyContinue).Source }
if (-not $python) { "$(Get-Date -Format s) ERROR python not found" | Add-Content $Log; exit 3 }

"$(Get-Date -Format s) START run_daily" | Add-Content $Log
$out = & $python (Join-Path $Root "run_agent.py") run @AgentArgs 2>&1
$code = $LASTEXITCODE
Scrub (($out | Out-String)) | Add-Content $Log
"$(Get-Date -Format s) END exit=$code" | Add-Content $Log

if ($code -ne 0) {
  try {   # best-effort toast-style notice; never fails the task
    Add-Type -AssemblyName System.Windows.Forms
    $n = New-Object System.Windows.Forms.NotifyIcon
    $n.Icon = [System.Drawing.SystemIcons]::Warning; $n.Visible = $true
    $n.ShowBalloonTip(10000, "Data Intelligence Agent", "Daily run failed (exit $code). See logs\ALERT.txt", "Warning")
    Start-Sleep -Seconds 2; $n.Dispose()
  } catch { }
}
exit $code
