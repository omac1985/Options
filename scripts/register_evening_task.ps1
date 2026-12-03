# Creates the Windows scheduled task for the evening paper-trading run.
# Run it yourself once: right-click this file > Run with PowerShell.
# Weekdays at 18:15 (this PC is on Eastern time = New York time), only while
# you are logged on, wakes the PC from sleep if needed. Places no orders.
# To remove it later: Unregister-ScheduledTask -TaskName "Options paper model evening run"

$name = "Options paper model evening run"
$repo = Split-Path -Parent $PSScriptRoot
$act = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\scripts\daily.ps1`"" `
    -WorkingDirectory $repo
$trg = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At "18:15"
$pr = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$set = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3) `
    -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $act -Trigger $trg -Principal $pr -Settings $set `
    -Description "Paper trading only: ingest, volatility, rules-2 decisions, grading. Places no orders." -Force | Out-Null

$t = Get-ScheduledTask -TaskName $name
Write-Host "Created: $name"
Write-Host "Runs: $($t.Actions[0].Execute) $($t.Actions[0].Arguments)"
Write-Host "Next run: $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime)"
Read-Host "Press Enter to close"
