# Registers (or updates) a Windows scheduled task that keeps the LoL data fresh without you running anything.
#
#   .\schedule_refresh.ps1             # register: every day at 04:00, or as soon as the PC is on after that
#   .\schedule_refresh.ps1 -Remove     # unregister
#
# The task runs `python -m lol_roles.auto_refresh auto` (see that file): a quick daily refresh of your games,
# mastery and pages, plus the weekly ladder crawl + role-model refit when it is due and it is night time.
# It runs as you, only while you are logged on, with no console window. Logs: data\logs\. Status: the live
# champ select page header, or data\gold\players\me\refresh_status.json.
param([switch]$Remove, [string]$Time = "04:00")

$name = "LoLDataProject refresh"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Output "Removed '$name'."
    return
}

$repo = $PSScriptRoot
$python = (Get-Command python).Source
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m lol_roles.auto_refresh auto" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Refresh LoLDataProject_26 data (lol_roles.auto_refresh auto)" -Force | Out-Null
$t = Get-ScheduledTask -TaskName $name
Write-Output "Registered '$name': daily at $Time (runs on next start if missed), $pythonw in $repo. State: $($t.State)"
