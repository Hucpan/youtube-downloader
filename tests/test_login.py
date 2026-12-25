"""Проверки входа через Firefox: поддельный профиль, без сети и без настоящих данных.
Запуск: python -m unittest discover tests"""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import yt_downloader as y  # noqa: E402

BOT = "ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies"
FAR_FUTURE = 4102444800


def make_profile(appdata, names):
    prof = os.path.join(appdata, "Mozilla", "Firefox", "Profiles", "t.default")
    os.makedirs(prof)
    db = sqlite3.connect(os.path.join(prof, "cookies.sqlite"))
    db.execute("CREATE TABLE moz_cookies (host TEXT, name TEXT, value TEXT, path TEXT, "
               "expiry INTEGER, isSecure INTEGER, originAttributes TEXT)")
    for n in names:
        db.execute("INSERT INTO moz_cookies VALUES ('.youtube.com', ?, 'fake', '/', ?, 1, '')", (n, FAR_FUTURE))
    db.commit()
    db.close()


class LoginTest(unittest.TestCase):
    def problem(self, names):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"APPDATA": d, "LOCALAPPDATA": d}):
            if names is not None:
                make_profile(d, names)
            return y.firefox_login_problem()

    def test_no_firefox(self):
        self.assertIn("Не найден вход", self.problem(None))

    def test_not_logged_in(self):
        self.assertIn("нет входа", self.problem(["PREF"]))

    def test_logged_in(self):
        self.assertIsNone(self.problem(["PREF", "LOGIN_INFO"]))

    def test_messages(self):
        self.assertIn("Входить через Firefox", y.explain(BOT, False))
        self.assertIn("даже со входом", y.explain(BOT, True))
        self.assertEqual(y.explain("ERROR: другое", False), "другое")


class AppTest(unittest.TestCase):
    def setUp(self):
        self.app = y.App()
        self.app.withdraw()

    def tearDown(self):
        self.app.destroy()

    def test_login_reaches_every_session(self):
        a = self.app
        a.use_login = False
        self.assertNotIn("cookiesfrombrowser", a._base_opts("x"))
        a.use_login = True
        self.assertEqual(a._base_opts("x")["cookiesfrombrowser"], ("firefox",))
        self.assertEqual(a._media_opts("x", [])["cookiesfrombrowser"], ("firefox",))

    def test_playlist_stops_on_bot_check(self):
        a = self.app
        a.use_login = False
        calls = []

        def fail(url, tmpl):
            calls.append(url)
            raise RuntimeError(BOT)

        with mock.patch.object(a, "_collect", return_value=[("1", ""), ("2", ""), ("3", "")]), \
                mock.patch.object(a, "_download_one", fail):
            a._worker("http://x")
        a.update()
        self.assertEqual(calls, ["1"])
        self.assertIn("осталось 2 видео", a.logbox.get("1.0", "end"))


if __name__ == "__main__":
    unittest.main()
