"""The real server against the pretend router: setup wizard backend, feature gating and the security checks.
Uses a temporary data folder and test credentials that only the pretend router accepts."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import mock_router
import server


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_data = config.DATA
        config.DATA = Path(cls.tmp.name)
        cls.mock = mock_router.MockRouter()
        cls.mock.start()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        server.Handler.port = cls.port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        server.RT.stop_all()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.mock.stop()
        config.DATA = cls.old_data
        cls.tmp.cleanup()

    # ---- helpers ----
    def call(self, method, path, body=None, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body)
            h.setdefault("Content-Type", "application/json")
            h.setdefault("Origin", "http://127.0.0.1:%d" % self.port)
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        text = r.read()
        conn.close()
        try:
            return r.status, json.loads(text), r
        except ValueError:
            return r.status, text, r

    def reset_brake(self):
        server.Setup.last_try, server.Setup.fails, server.Setup.blocked_until = 0.0, 0, 0.0

    def wizard_test(self, url, password, user="admin"):
        self.reset_brake()
        return self.call("POST", "/api/setup/test", {"url": url, "username": user, "password": password})

    # ---- tests, in the order a new user goes through them ----
    def test_1_not_configured_sends_you_to_setup(self):
        status, _, r = self.call("GET", "/")
        self.assertEqual((status, r.getheader("Location")), (302, "/setup"))
        status, body, _ = self.call("GET", "/api/live")
        self.assertFalse(body["configured"])
        self.assertEqual(self.call("GET", "/setup")[0], 200)

    def test_2_foreign_hosts_and_origins_are_refused(self):
        self.assertEqual(self.call("GET", "/api/config", headers={"Host": "evil.example:80"})[0], 403)
        self.assertEqual(self.call("POST", "/api/rename", {"mac": "02:00:5e:10:00:01", "name": "x"}, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/rename", raw="{}", headers={"Content-Type": "text/plain"})[0], 403)

    def test_3_only_the_web_folder_is_served(self):
        for path in ("/server.py", "/config.py", "/data/config.json", "/data/secret.bin", "/tests/test_server.py", "/../config.py", "/web/"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_4_wrong_password_tries_once_and_is_braked(self):
        before = self.mock.logins
        status, body, _ = self.wizard_test(self.mock.url, "not-the-password")
        self.assertEqual(self.mock.logins, before + 1)
        self.assertFalse(body["ok"])
        self.assertEqual(body["kind"], "login")
        status, body, _ = self.call("POST", "/api/setup/test", {"url": self.mock.url, "username": "admin", "password": "again"})
        self.assertEqual((status, body["kind"]), (429, "wait"))  # no hammering the router
        self.assertEqual(self.mock.logins, before + 1)

    def test_5_three_failures_lock_the_wizard_for_a_while(self):
        self.reset_brake()
        for _ in range(3):
            server.Setup.last_try = 0.0
            self.call("POST", "/api/setup/test", {"url": self.mock.url, "username": "admin", "password": "nope"})
        server.Setup.last_try = 0.0
        status, body, _ = self.call("POST", "/api/setup/test", {"url": self.mock.url, "username": "admin", "password": mock_router.PASSWORD})
        self.assertEqual(status, 429)
        self.assertIn("Wait", body["error"])

    def test_6_addresses_outside_your_network_are_refused(self):
        for url in ("8.8.8.8", "https://1.1.1.1", "http://93.184.216.34"):
            status, body, _ = self.wizard_test(url, "whatever")
            self.assertEqual((status, body["kind"]), (400, "address"), url)

    def test_7_unreachable_router_gives_a_clear_message(self):
        status, body, _ = self.wizard_test("http://127.0.0.1:1", "x")
        self.assertFalse(body["ok"])
        self.assertEqual(body["kind"], "unreachable")

    def test_8_good_password_reports_model_and_supported_features(self):
        status, body, _ = self.wizard_test(self.mock.url, mock_router.PASSWORD)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["model"], "HG8145V5 (simulated)")
        self.assertEqual(body["device_count"], len(mock_router.DEVICES))
        self.assertTrue(all(f["ok"] for f in body["features"].values()))

    def test_9_a_limited_router_shows_unsupported_features(self):
        limited = mock_router.MockRouter(has_optic=False, has_usb=False)
        limited.start()
        try:
            status, body, _ = self.wizard_test(limited.url, mock_router.PASSWORD)
            self.assertFalse(body["features"]["health"]["ok"])
            self.assertFalse(body["features"]["usb"]["ok"])
            self.assertTrue(body["features"]["live"]["ok"])
        finally:
            limited.stop()

    def test_91_save_starts_only_the_chosen_features(self):
        self.wizard_test(self.mock.url, mock_router.PASSWORD)
        feats = {"usage": True, "quality": False, "log": True, "alerts": False, "health": True, "connection": True,
                 "wifi": False, "usb": False, "speedtest": False}
        status, body, _ = self.call("POST", "/api/setup/save", {"url": self.mock.url, "username": "admin", "password": mock_router.PASSWORD,
                                                                "features": feats, "speedtest_minutes": 60, "trust_current": True, "desktop_shortcut": False})
        self.assertTrue(body["ok"], body)
        live = {}
        for _ in range(40):  # up to ~10 seconds for the first readings
            live = self.call("GET", "/api/live")[1]
            if live.get("ok") and live.get("devices") and live.get("conn") and live.get("router"):
                break
            time.sleep(0.25)
        self.assertTrue(live["ok"], live)
        self.assertEqual(len(live["devices"]), len(mock_router.DEVICES))
        self.assertIn("usage", live)
        self.assertIn("conn", live)                                   # connection: on
        self.assertIn("rx_dbm", live["router"])                       # health: on
        for key in ("bands", "usb", "ping_net", "cap_down"):          # wifi, usb, quality, speedtest: off
            self.assertNotIn(key, live, key)
        self.assertFalse(live["features"]["usb"])
        self.assertEqual(live["router_model"], "HG8145V5 (simulated)")
        self.assertTrue(all(d["mac"] in live["names"] for d in live["devices"]))  # "these are my devices"
        self.assertEqual(self.call("GET", "/")[0], 200)               # configured now: the dashboard itself

    def test_92_rename_is_saved_and_survives(self):
        mac = mock_router.mac_of(5)
        status, body, _ = self.call("POST", "/api/rename", {"mac": mac, "name": "Printer <b>", "kind": "tv"})
        self.assertEqual(body["names"][mac], {"name": "Printer b", "kind": "tv"})  # angle brackets stripped
        self.assertEqual(json.loads((config.DATA / "devices.json").read_text())[mac]["name"], "Printer b")
        self.assertEqual(self.call("POST", "/api/rename", {"mac": "not-a-mac", "name": "x"})[0], 400)

    def test_93_no_file_in_the_data_folder_holds_the_password(self):
        for p in config.DATA.iterdir():
            self.assertNotIn(mock_router.PASSWORD.encode(), p.read_bytes(), p.name)
        status, body, _ = self.call("GET", "/api/config")
        self.assertNotIn(mock_router.PASSWORD, json.dumps(body))
        self.assertTrue(body["has_password"])


if __name__ == "__main__":
    unittest.main()
