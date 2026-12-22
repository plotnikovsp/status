"""Тесты сторожа без сети: проверки сайтов, Telegram и время подменяются. Запуск: python3 -m unittest -v"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check  # noqa: E402

URLS = ["https://a.ru/", "https://b.ru/", "https://c.su/"]


class Harness:
    def __init__(self, case: unittest.TestCase):
        self.tmp = tempfile.TemporaryDirectory()
        case.addCleanup(self.tmp.cleanup)
        self.now = 1_800_000_000.0
        self.down: set[str] = set()
        self.down_after_pause: set[str] | None = None  # что не отвечает при перепроверке (None — то же)
        self.sent: list[str] = []
        self.slept = 0
        patches = [
            mock.patch.object(check, "STATE", Path(self.tmp.name) / "state" / "state.json"),
            mock.patch.object(check, "targets", lambda: [(u, 200, "") for u in URLS]),
            mock.patch.object(check, "probe", self.probe),
            mock.patch.object(check, "telegram", lambda text, chat=None: self.sent.append(text) or True),
            mock.patch.object(check.time, "time", lambda: self.now),
            mock.patch.object(check.time, "sleep", self.sleep),
        ]
        for p in patches:
            p.start()
            case.addCleanup(p.stop)

    def probe(self, url, expect, marker):
        bad = self.down if (self.slept == 0 or self.down_after_pause is None) else self.down_after_pause
        return "timed out" if url in bad else None

    def sleep(self, sec):
        if sec >= check.CONFIRM_PAUSE:
            self.slept += 1

    def run(self, source="server", minutes=10):
        self.now += minutes * 60
        self.slept = 0
        with mock.patch.dict(os.environ, {"CHECK_SOURCE": source}):
            return check.run_check()

    def take(self):
        out, self.sent = self.sent, []
        return out


class RunCheck(unittest.TestCase):
    def setUp(self):
        self.h = Harness(self)

    def test_two_fails_in_a_row_alert_once(self):
        h = self.h
        h.run()  # первая проверка: всё в порядке
        h.down = {URLS[0]}
        self.assertEqual(h.run(), 0)
        self.assertEqual(h.take(), [])
        self.assertEqual(h.run(), 1)
        msgs = h.take()
        self.assertEqual(len(msgs), 1)
        self.assertIn(URLS[0], msgs[0])
        self.assertEqual(h.run(), 0)  # тот же адрес — без повторной тревоги
        self.assertEqual(h.take(), [])

    def test_new_site_alerts_while_other_still_down(self):
        """Регрессия 03.12–16.12: один сайт недоступен, общая отметка глушила тревоги о всех остальных сайтах."""
        h = self.h
        h.run()
        h.down = {URLS[2]}
        h.run(); h.run()
        h.take()
        h.down = {URLS[2], URLS[0]}
        self.assertEqual(h.run(), 0)
        self.assertEqual(h.run(), 1)
        msg = h.take()[0]
        self.assertIn(URLS[0], msg)
        self.assertIn("По-прежнему недоступны: " + URLS[2], msg)

    def test_recovery_message_per_site(self):
        h = self.h
        h.run()
        h.down = {URLS[0], URLS[1]}
        h.run(); h.run()
        h.take()
        h.down = {URLS[1]}
        h.run()
        msgs = h.take()
        self.assertEqual(len(msgs), 1)
        self.assertIn("снова доступны", msgs[0])
        self.assertIn(URLS[0], msgs[0])
        self.assertNotIn(URLS[1], msgs[0])

    def test_single_blip_no_alert_no_recovery_message(self):
        h = self.h
        h.run()
        h.down = {URLS[0]}
        h.run()
        h.down = set()
        h.run()
        self.assertEqual(h.take(), [])

    def test_sparse_checks_confirm_in_same_run(self):
        h = self.h
        h.run(source="schedule")
        h.down = {URLS[0]}
        self.assertEqual(h.run(source="schedule", minutes=480), 1)
        self.assertEqual(h.slept, 1)
        self.assertIn(URLS[0], h.take()[0])

    def test_sparse_blip_cleared_by_recheck(self):
        h = self.h
        h.run(source="schedule")
        h.down, h.down_after_pause = {URLS[0]}, set()
        self.assertEqual(h.run(source="schedule", minutes=480), 0)
        self.assertEqual(h.take(), [])
        st = check.load()
        self.assertEqual(st["down"], {})
        m = next(iter(st["months"].values()))
        self.assertEqual(m["ok"], m["total"])

    def test_frequent_checks_do_not_wait(self):
        h = self.h
        h.run()
        h.down = {URLS[0]}
        h.run()
        self.assertEqual(h.slept, 0)

    def test_schedule_right_after_server_is_skipped(self):
        h = self.h
        h.run()
        h.run(source="schedule", minutes=2)
        m = next(iter(check.load()["months"].values()))
        self.assertEqual(m["total"], 1)
        self.assertEqual(m["by_source"], {"server": 1})

    def test_server_silent_then_back(self):
        h = self.h
        h.run()
        self.assertEqual(h.run(source="schedule", minutes=60), 1)
        msgs = h.take()
        self.assertEqual(len(msgs), 1)
        self.assertIn("не запускает внешние проверки", msgs[0])
        self.assertEqual(h.run(source="schedule", minutes=300), 0)  # без повторов
        self.assertEqual(h.take(), [])
        h.run()
        self.assertIn("снова запускает", h.take()[0])

    def test_no_server_heartbeat_before_install(self):
        h = self.h
        h.run(source="schedule")
        self.assertEqual(h.run(source="schedule", minutes=600), 0)
        self.assertEqual(h.take(), [])

    def test_daily_reminder(self):
        h = self.h
        h.run()
        h.down = {URLS[2]}
        h.run(); h.run()
        h.take()
        for _ in range(6 * 23):
            h.run()
        self.assertEqual(h.take(), [])
        for _ in range(6 * 2):
            h.run()
        msgs = h.take()
        self.assertEqual(len(msgs), 1)
        self.assertIn("всё ещё недоступны", msgs[0])

    def test_old_state_migrates(self):
        h = self.h
        check.save({"fails": 40, "alerted": True, "first_bad": h.now - 86400, "months": {}})
        h.down = {URLS[2]}
        h.run(); h.run()
        self.assertIn(URLS[2], h.take()[0])
        st = check.load()
        self.assertNotIn("alerted", st)


class Report(unittest.TestCase):
    def test_report_lists_sources(self):
        h = Harness(self)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(check, "ROOT", Path(d)):
            prev = (check.datetime.now(check.MSK).replace(day=1) - check.timedelta(days=1)).strftime("%Y-%m")
            check.save({"months": {prev: {"total": 10, "ok": 9, "incidents": 1,
                                          "by_source": {"server": 8, "schedule": 2}}}})
            check.run_report()
            text = (Path(d) / "reports" / f"{prev}.md").read_text(encoding="utf-8")
        self.assertIn("с HOME-PC — 8", text)
        self.assertIn("по расписанию GitHub — 2", text)
        self.assertTrue(h.sent)


class Targets(unittest.TestCase):
    def test_targets_parse(self):
        rows = check.targets()
        urls = [u for u, _, _ in rows]
        self.assertEqual(len(urls), len(set(urls)))
        for site in ("6stulev.ru", "jpgtodoc.ru", "dostavka-zadonsk.ru", "brokerradar.ru"):
            self.assertTrue(any(site in u for u in urls), site)
        for u, code, _ in rows:
            self.assertTrue(u.startswith("https://"))
            self.assertIn(code, (200, 401))


if __name__ == "__main__":
    unittest.main()
