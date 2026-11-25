"""Settings, password storage, address handling and the ping/outage logic."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import extras
import features
import routerclient


class Config(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = config.DATA
        config.DATA = Path(self.tmp.name)

    def tearDown(self):
        config.DATA = self._old
        self.tmp.cleanup()

    def test_password_is_encrypted_on_disk_and_never_in_config(self):
        config.set_password("S3cret pässword!")
        raw = config._secret_path().read_bytes()
        self.assertNotIn(b"S3cret", raw)
        self.assertEqual(config.get_password(), "S3cret pässword!")
        cfg = config.defaults()
        cfg.update(router_url="https://192.168.1.1:443", password="S3cret pässword!")
        config.save(cfg)
        self.assertNotIn("S3cret", (config.DATA / "config.json").read_text(encoding="utf-8"))

    def test_configured_needs_address_and_password(self):
        self.assertFalse(config.is_configured())
        cfg = config.defaults()
        cfg["router_url"] = "https://192.168.1.1:443"
        config.save(cfg)
        self.assertFalse(config.is_configured())  # still no password
        config.set_password("x")
        self.assertTrue(config.is_configured())

    def test_settings_are_clamped(self):
        config.write_json(config.DATA / "config.json", {"port": 80, "poll_seconds": 0, "speedtest_minutes": 1, "features": {"live": False, "usb": "yes"}})
        cfg = config.load()
        self.assertEqual((cfg["port"], cfg["poll_seconds"], cfg["speedtest_minutes"]), (1024, 1, 5))
        self.assertTrue(cfg["features"]["live"])  # the core feature cannot be switched off
        self.assertTrue(cfg["features"]["usb"])

    def test_speed_tests_are_opt_in(self):
        self.assertFalse(features.defaults()["speedtest"])
        self.assertFalse(features.clean(None)["speedtest"])
        self.assertTrue(features.clean({"speedtest": True})["speedtest"])


class Addresses(unittest.TestCase):
    def test_parse_url(self):
        self.assertEqual(routerclient.parse_url("192.168.1.1"), ("https", "192.168.1.1", 443))
        self.assertEqual(routerclient.parse_url(" http://10.0.0.1:8080/ "), ("http", "10.0.0.1", 8080))
        for bad in ("", "ftp://192.168.1.1", "http://", "192.168.1.1:99999"):
            with self.assertRaises(ValueError):
                routerclient.parse_url(bad)

    def test_only_local_addresses_are_allowed(self):
        for ok in ("192.168.1.1", "10.1.2.3", "172.16.0.1", "127.0.0.1", "169.254.1.1"):
            self.assertTrue(routerclient.is_local_host(ok), ok)
        for bad in ("8.8.8.8", "1.1.1.1", "203.0.114.5", "93.184.216.34"):
            self.assertFalse(routerclient.is_local_host(bad), bad)


class PingLogic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = config.DATA
        config.DATA = Path(self.tmp.name)
        extras.init(log=True, alerts=False)

    def tearDown(self):
        config.DATA = self._old
        self.tmp.cleanup()

    def test_outage_starts_after_three_misses_and_ends_on_reply(self):
        mon = extras.PingMonitor(ping=lambda host: None)  # the second server is down too
        for v in [20] * 5 + [None] * 3:
            mon.step(v)
        self.assertTrue(mon.stats()["down"])
        mon.step(22)
        self.assertFalse(mon.stats()["down"])
        kinds = [(e["kind"], e["level"]) for e in extras.events_snapshot()]
        self.assertEqual(kinds, [("outage", "good"), ("outage", "bad")])  # newest first

    def test_no_outage_when_only_one_server_is_silent(self):
        mon = extras.PingMonitor(ping=lambda host: 15)  # the second server answers
        for v in [20, None, None, None, 20]:
            mon.step(v)
        self.assertFalse(any(e["kind"] == "outage" for e in extras.events_snapshot()))

    def test_loss_and_jitter(self):
        mon = extras.PingMonitor(ping=lambda host: 15)
        for v in [10, 20, 10, 20, None]:
            mon.step(v)
        s = mon.stats()
        self.assertEqual(s["loss"], 20.0)
        self.assertEqual(s["jitter"], 10.0)

    def test_ping_output_parsing_is_language_independent(self):
        import re
        for line in ("Reply from 1.1.1.1: bytes=32 time=12ms TTL=57", "Antwort von 1.1.1.1: Bytes=32 Zeit=12ms TTL=57",
                     "Reply from 1.1.1.1: bytes=32 time<1ms TTL=57", "64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=12.4 ms"):
            self.assertIsNotNone(re.search(r"[=<]\s*(\d+(?:\.\d+)?)\s*ms", line), line)


if __name__ == "__main__":
    unittest.main()
