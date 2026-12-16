"""Внешний сторож сайтов HOME-PC: проверка с серверов GitHub раз в 10 минут (workflow uptime.yml).

Режимы: check — проверить сайты из targets.txt; report — отчёт за прошлый месяц в reports/; setup — прислать каждому,
кто нажал «Старт» у бота, его id для секрета TG_CHAT; test — пробное сообщение в TG_CHAT; probe — только показать
код ответа, переадресацию, время и заголовок каждого адреса (без состояния и сообщений; для новых сайтов).

Кто запускает (переменная CHECK_SOURCE): server — HOME-PC раз в 10 минут через workflow_dispatch (server/), основной
путь; schedule — расписание GitHub, запасной путь: на деле оно срабатывает 2–4 раза в сутки (за 11.2026 — 74 запуска
вместо 4 320). Поэтому:
- если предыдущая проверка была давно (больше 20 минут), неудача перепроверяется через 2 минуты в том же запуске и
  сразу считается второй неудачей подряд — тревога не ждёт следующего редкого запуска;
- запуск по расписанию сразу после проверки с сервера пропускается, чтобы не считать одно и то же дважды;
- запуск по расписанию смотрит, давно ли были запуски с сервера: дольше 40 минут — сообщение «сервер перестал
  запускать проверки» (сервер выключен, нет связи или сломалась задача). Если при этом и сайты не отвечают — это
  обычная тревога о недоступности.

Тревога — после двух неудачных проверок подряд: сообщение в Telegram и упавший запуск (письмо от GitHub). Пока сайты
недоступны, следующие запуски не падают и не пишут, чтобы не присылать письмо каждые 10 минут; когда всё снова
в порядке — сообщение «снова доступны» с длительностью простоя. Состояние между запусками — state/state.json
(кэш Actions). Репозиторий публичный, поэтому в журнал и сообщения — только адреса сайтов и коды ответов: IP
вырезаются, токен бота и id чата — только из секретов."""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

MSK = timezone(timedelta(hours=3))
ROOT = Path(__file__).parent
STATE = ROOT / "state" / "state.json"
ATTEMPTS, PAUSE, TIMEOUT = 2, 10, 20  # вторая попытка — через 10 с: единичный обрыв не считается неудачей
SPARSE = 20 * 60      # предыдущая проверка старше — проверки редкие, неудачу подтверждаем в том же запуске
CONFIRM_PAUSE = 120   # через сколько секунд перепроверять
DEDUP = 5 * 60        # запуск по расписанию в течение 5 минут после проверки с сервера — лишний
SERVER_STALE = 40 * 60  # столько без запусков с сервера — сообщение «сервер перестал запускать проверки»
SOURCES = ("server", "schedule", "manual")
UA = "status-watch (+https://github.com/plotnikovsp/status)"
IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\[?[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){3,7}\]?")


def scrub(text: str) -> str:
    return IP.sub("<ip>", text)


def targets() -> list[tuple[str, int, str]]:
    out = []
    for line in (ROOT / "targets.txt").read_text(encoding="utf-8").splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2:
            out.append((parts[0], int(parts[1]), " ".join(parts[2:])))
    return out


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def probe(url: str, expect: int, marker: str) -> str | None:
    """None — в порядке, иначе причина."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    started = time.monotonic()
    try:
        with OPENER.open(req, timeout=TIMEOUT) as r:
            code, body = r.status, r.read(512_000)
    except urllib.error.HTTPError as e:
        code, body = e.code, b""
    except Exception as e:  # обрыв, таймаут, сертификат, DNS
        return scrub(f"{type(e).__name__}: {getattr(e, 'reason', e)}")[:200]
    took = time.monotonic() - started
    if code != expect:
        return f"HTTP {code}, ожидался {expect}"
    if marker and marker.encode("utf-8") not in body:
        return f"HTTP {code}, но на странице нет «{marker}»"
    if took > TIMEOUT * 0.75:
        return f"HTTP {code}, но ответ за {took:.0f} с"
    return None


def check_all(only: set[str] | None = None) -> dict[str, str]:
    bad = {}
    for url, expect, marker in targets():
        if only is not None and url not in only:
            continue
        for attempt in range(ATTEMPTS):
            why = probe(url, expect, marker)
            if why is None:
                break
            if attempt + 1 < ATTEMPTS:
                time.sleep(PAUSE)
        if why:
            bad[url] = why
    return bad


def telegram(text: str, chat: str | None = None) -> bool:
    token, chat = os.environ.get("TG_TOKEN", ""), chat or os.environ.get("TG_CHAT", "")
    if not token or not chat:
        print("::warning::Telegram не настроен (секреты TG_TOKEN и TG_CHAT) — только письмо от GitHub")
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20) as r:
            return r.status == 200
    except Exception as e:  # текст ошибки может содержать адрес с токеном — не печатаем
        print(f"::warning::сообщение в Telegram не отправлено ({type(e).__name__})")
        return False


def load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts, MSK).strftime("%d.%m %H:%M")


def source() -> str:
    src = os.environ.get("CHECK_SOURCE", "") or "manual"
    return src if src in SOURCES else "manual"


def server_heartbeat(state: dict, now: float, src: str) -> int:
    """Следит, запускает ли HOME-PC проверки. 1 — упавший запуск (письмо от GitHub), 0 — нет."""
    if src == "server":
        if state.get("server_silent"):
            telegram(f"HOME-PC снова запускает внешние проверки (молчал с {fmt(state.get('last_server', now))} МСК).")
        state["last_server"] = now
        state["server_silent"] = False
        return 0
    last = state.get("last_server")
    if src != "schedule" or not last or now - last < SERVER_STALE or state.get("server_silent"):
        return 0
    state["server_silent"] = True
    telegram(f"HOME-PC не запускает внешние проверки с {fmt(last)} МСК: сервер выключен, нет связи "
             "или сломалась задача «status-dispatch». Сайты проверяет только редкое расписание GitHub.")
    print("::error::нет запусков с сервера дольше 40 минут — сообщение отправлено")
    return 1


def run_check() -> int:
    state, now, src = load(), time.time(), source()
    prev_check = state.get("last_check", 0)
    if src == "schedule" and state.get("last_server") and now - state["last_server"] < DEDUP:
        print("::notice::проверка с сервера была только что — запуск по расписанию пропущен")
        return 0
    code = server_heartbeat(state, now, src)
    bad = check_all()
    if bad and now - prev_check > SPARSE and state.get("fails", 0) == 0:
        # проверки редкие: не ждём следующего запуска, подтверждаем неудачу сейчас
        print(f"::notice::неудача, предыдущая проверка давно — перепроверка через {CONFIRM_PAUSE} с")
        time.sleep(CONFIRM_PAUSE)
        again = check_all(set(bad))
        if again:
            state["fails"] = 1  # первая неудача — до паузы; ниже прибавится вторая
            state["first_bad"] = now
            bad = again
        else:
            print("::notice::при перепроверке все адреса в порядке")
            bad = {}
    state["last_check"] = now
    month = datetime.fromtimestamp(now, MSK).strftime("%Y-%m")
    m = state.setdefault("months", {}).setdefault(month, {"total": 0, "ok": 0, "incidents": 0})
    m["total"] += 1
    by = m.setdefault("by_source", {})
    by[src] = by.get(src, 0) + 1
    if not bad:
        m["ok"] += 1
        if state.get("alerted"):
            minutes = int((now - state.get("first_bad", now)) // 60)
            telegram(f"HOME-PC: сайты снова доступны снаружи. Простой — около {minutes} мин "
                     f"(с {fmt(state.get('first_bad', now))} МСК).")
        state.update(fails=0, alerted=False)
        state.pop("first_bad", None)
        print(f"::notice::все {len(targets())} адресов в порядке")
    else:
        state["fails"] = state.get("fails", 0) + 1
        state.setdefault("first_bad", now)
        lines = "\n".join(f"- {u}: {w}" for u, w in bad.items())
        for u, w in bad.items():
            print(f"::warning title={u}::{w}")
        if state["fails"] >= 2 and not state.get("alerted"):
            state["alerted"] = True
            m["incidents"] += 1
            telegram(f"Тревога HOME-PC: сайты недоступны снаружи — {state['fails']} проверки подряд, "
                     f"с {fmt(state['first_bad'])} МСК.\n{lines}\n\nПроверка с серверов GitHub.")
            print("::error::две неудачные проверки подряд — тревога отправлена")
            code = 1  # упавший запуск — письмо от GitHub
    # месяцы старше года не храним
    for old in sorted(state["months"])[:-13]:
        del state["months"][old]
    save(state)
    summary(f"Запуск: {src}. Проверено адресов: {len(targets())}, не в порядке: {len(bad)}" + "".join(f"\n- {u}: {w}" for u, w in bad.items()))
    return code


def run_report() -> int:
    state = load()
    first = datetime.now(MSK).replace(day=1)
    prev = (first - timedelta(days=1)).strftime("%Y-%m")
    m = state.get("months", {}).get(prev)
    if not m or not m.get("total"):
        print(f"::warning::за {prev} проверок нет — отчёт не пишется")
        return 0
    pct = 100 * m["ok"] / m["total"]
    down = (m["total"] - m["ok"]) * 10
    text = (f"# Доступность сайтов HOME-PC за {prev}\n\n"
            f"- Доступность снаружи: **{pct:.2f} %** ({m['ok']} из {m['total']} проверок)\n"
            f"- Неудачных проверок: {m['total'] - m['ok']} (примерно {down} мин)\n"
            f"- Тревог (две неудачи подряд): {m['incidents']}\n")
    by = m.get("by_source")
    if by:
        names = {"server": "с HOME-PC", "schedule": "по расписанию GitHub", "manual": "вручную"}
        text += "- Кто запускал: " + ", ".join(f"{names.get(k, k)} — {v}" for k, v in sorted(by.items())) + "\n"
    text += ("\nПроверка с серверов GitHub, запуск раз в 10 минут с HOME-PC (запасной — расписание GitHub); "
             "адреса — targets.txt. Около 4 320 проверок в месяц — норма; заметно меньше — сервер не запускал "
             "проверки (выключен или нет связи).\n")
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / f"{prev}.md").write_text(text, encoding="utf-8")
    telegram(f"HOME-PC за {prev}: сайты доступны снаружи {pct:.2f} % времени, тревог — {m['incidents']}.")
    print(text)
    return 0


def run_setup() -> int:
    token = os.environ.get("TG_TOKEN", "")
    if not token:
        print("::error::нет секрета TG_TOKEN")
        return 1
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20) as r:
        updates = json.load(r).get("result", [])
    chats = {u["message"]["chat"]["id"] for u in updates if "message" in u}
    for chat in chats:  # id — только в сообщении самому человеку, не в журнал публичного репозитория
        telegram(f"Ваш id: {chat}\nВставьте его в секрет TG_CHAT репозитория status.", str(chat))
    print(f"::notice::отправлено сообщений с id: {len(chats)} (нет — нажмите у бота «Старт» и запустите снова)")
    return 0


def run_probe() -> int:
    """Код ответа, переадресация, время и заголовок каждого адреса — чтобы выбрать код и слово для targets.txt."""
    groups: dict[frozenset, str] = {}  # одинаковые адреса — одной буквой: сами IP в публичный журнал не пишем
    for url, expect, marker in targets():
        host = urllib.parse.urlsplit(url).hostname or ""
        try:
            ips = frozenset(a[4][0] for a in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP))
            dns = "адрес " + groups.setdefault(ips, "ABCDEFGHIJ"[len(groups) % 10])
        except OSError as e:
            dns = f"DNS: {type(e).__name__}"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        started, where, body = time.monotonic(), "", b""
        try:
            with OPENER.open(req, timeout=TIMEOUT) as r:
                code, body = r.status, r.read(512_000)
        except urllib.error.HTTPError as e:
            code, where = e.code, e.headers.get("Location", "") or ""
        except Exception as e:
            why = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
            print(f"{url}: {dns}, {scrub(why)[:200]}")
            continue
        took = time.monotonic() - started
        title = re.search(rb"<title[^>]*>(.*?)</title>", body, re.S | re.I)
        title_text = title.group(1).decode("utf-8", "replace").strip()[:100] if title else ""
        has = "—" if not marker else ("есть" if marker.encode("utf-8") in body else "НЕТ")
        line = (f"{url}: {dns}, HTTP {code} (ждём {expect}), {took:.1f} с, слово «{marker}»: {has}, "
                f"заголовок: {title_text!r}" + (f", переадресация на {scrub(where)}" if where else ""))
        print(line)
        summary("- " + line)
    return 0


def run_test() -> int:
    ok = telegram("Сторож HOME-PC снаружи: пробное сообщение. Тревога придёт сюда после двух неудачных проверок подряд.")
    return 0 if ok else 1


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    sys.exit({"check": run_check, "report": run_report, "setup": run_setup, "test": run_test, "probe": run_probe}[mode]())
