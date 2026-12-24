# Запуск проверок с HOME-PC

Расписание GitHub для этого репозитория срабатывает 2–4 раза в сутки вместо 144 (за ноябрь 2026 — 74 запуска),
поэтому проверку раз в 10 минут запускает сам HOME-PC: задача Планировщика `status-dispatch` вызывает `dispatch.ps1`,
а тот просит GitHub запустить workflow Uptime (`workflow_dispatch`, `source=server`). Проверяют сайты по-прежнему
серверы GitHub — снаружи. Расписание GitHub осталось запасным: если HOME-PC дольше 40 минут не запускал проверки
(выключен, нет связи, сломалась задача), ближайший запуск по расписанию пришлёт сообщение в Telegram и письмо.

Прав администратора не нужно; служб и других задач установка не трогает.

## Установка

1. **Токен** (создаётся вручную): GitHub → Settings → Developer settings → Fine-grained tokens → Generate:
   репозиторий только `plotnikovsp/status`, права — **Actions: Read and write** (больше ничего), срок — год
   (напоминание о продлении — в «Сроках»).
2. **Файл токена** (создаётся вручную, в сеансе `plotnikovsp` на HOME-PC — по RDP или Moonlight; в задание очереди токен
   не передаётся):
   ```powershell
   New-Item -ItemType Directory -Force D:\ai\status-dispatch | Out-Null
   Read-Host 'Токен' -AsSecureString | ConvertFrom-SecureString | Set-Content D:\ai\status-dispatch\token.dpapi
   ```
   Файл зашифрован DPAPI: прочитать его может только пользователь `plotnikovsp` на этом компьютере.
3. **Задание очереди** (после «Разрешить»): скопировать `dispatch.ps1` в `D:\ai\status-dispatch\`, выполнить
   `install.ps1`, один раз запустить задачу и показать `dispatch.log` — там должно быть `ok 204`.

Задача работает, пока пользователь `plotnikovsp` вошёл в систему (в этом сеансе работает и исполнитель очереди).

## Откат

`Unregister-ScheduledTask -TaskName status-dispatch -Confirm:$false`; папку `D:\ai\status-dispatch` можно удалить,
токен — отозвать на GitHub. Сторож вернётся к одному расписанию GitHub.
