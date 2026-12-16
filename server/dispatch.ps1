# Запуск внешней проверки сайтов (workflow Uptime репозитория plotnikovsp/status) с HOME-PC раз в 10 минут.
# Вызывает задача Планировщика «status-dispatch» (install.ps1). Сам ничего не проверяет и ничего на сервере не меняет:
# только просит GitHub запустить проверку со своих серверов. Токен — DPAPI-файл token.dpapi рядом со скриптом
# (расшифровать может только пользователь, который его создал, на этом компьютере); как создать — README.md.
# Журнал — dispatch.log рядом (последние 500 строк), в нём только время и код ответа GitHub.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $here 'dispatch.log'

function Write-Log([string]$text) {
    $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $text
    $old = @()
    if (Test-Path $log) { $old = @(Get-Content -LiteralPath $log -Encoding UTF8 -Tail 499) }
    [IO.File]::WriteAllLines($log, [string[]]($old + $line), (New-Object Text.UTF8Encoding $false))
}

try {
    # Set-Content дописывает перевод строки, а ConvertTo-SecureString на нём падает с FormatException — обрезаем.
    $secure = (Get-Content -LiteralPath (Join-Path $here 'token.dpapi') -Raw).Trim() | ConvertTo-SecureString
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
} catch {
    Write-Log ('нет токена: ' + $_.Exception.GetType().Name)
    exit 2
}

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$body = '{"ref":"main","inputs":{"mode":"check","source":"server"}}'
$headers = @{
    Authorization          = 'Bearer ' + $token
    Accept                 = 'application/vnd.github+json'
    'X-GitHub-Api-Version' = '2022-11-28'
    'User-Agent'           = 'status-dispatch'
}
$uri = 'https://api.github.com/repos/plotnikovsp/status/actions/workflows/uptime.yml/dispatches'
for ($try = 1; $try -le 3; $try++) {
    try {
        $r = Invoke-WebRequest -Uri $uri -Method Post -Headers $headers -Body $body -ContentType 'application/json' `
            -UseBasicParsing -TimeoutSec 30
        Write-Log ('ok ' + [int]$r.StatusCode)
        exit 0
    } catch {
        $code = 0
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        Write-Log ('попытка ' + $try + ': ' + $(if ($code) { 'HTTP ' + $code } else { $_.Exception.GetType().Name }))
        if ($code -eq 401 -or $code -eq 403 -or $code -eq 404 -or $code -eq 422) { exit 1 }  # токен или права — повтор не поможет
        Start-Sleep -Seconds 20
    }
}
exit 1
