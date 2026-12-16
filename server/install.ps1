# Ставит задачу Планировщика «status-dispatch»: раз в 10 минут запускать dispatch.ps1 от текущего пользователя.
# Прав администратора не нужно. Службы и другие задачи не трогает. Откат: uninstall — Unregister-ScheduledTask
# -TaskName status-dispatch -Confirm:$false (и папку D:\ai\status-dispatch можно удалить).
param([string]$Dir = 'D:\ai\status-dispatch')
$ErrorActionPreference = 'Stop'
$script = Join-Path $Dir 'dispatch.ps1'
if (-not (Test-Path $script)) { throw ('нет ' + $script) }
# conhost --headless (Windows 11): без окна консоли, которое иначе мелькало бы на рабочем столе раз в 10 минут.
$action = New-ScheduledTaskAction -Execute 'conhost.exe' `
    -Argument ('--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $script + '"') `
    -WorkingDirectory $Dir
$start = (Get-Date).Date.AddMinutes([Math]::Ceiling((Get-Date).TimeOfDay.TotalMinutes / 10) * 10 + 1)
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 10) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
Register-ScheduledTask -TaskName 'status-dispatch' -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Внешняя проверка сайтов: просит GitHub запустить Uptime (plotnikovsp/status). Ничего не меняет.' `
    -Force | Out-Null
Get-ScheduledTask -TaskName 'status-dispatch' | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
