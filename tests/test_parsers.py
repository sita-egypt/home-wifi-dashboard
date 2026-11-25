"""Parsers against pages from the pretend router (the same format as the real admin pages; all data invented)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mock_router
import parsers
import routerclient

M = mock_router.MockRouter()
P = routerclient.PAGES


class Parsers(unittest.TestCase):
    def test_unescape_and_objects(self):
        text = 'x = new Thing("a\\x2db","1\\x2e2\\x2e3\\x2e4"), new Thing("c","d")'
        self.assertEqual(parsers.js_objects(text, "Thing"), [["a-b", "1.2.3.4"], ["c", "d"]])

    def test_devices_deduplicated_and_named(self):
        devs = parsers.parse_devices(M.page(P["devices"]))
        self.assertEqual(len(devs), len(mock_router.DEVICES))  # the router lists each twice
        self.assertIn("Living-Room-TV", [d["name"] for d in devs])
        self.assertTrue(all(parsers.MAC_RE.match(d["mac"]) for d in devs))

    def test_stations(self):
        st = parsers.parse_stations(M.page(P["stations"]))
        phone = st[mock_router.mac_of(2)]
        self.assertEqual((phone["link_down"], phone["link_up"], phone["rssi"]), (390, 433, -52))

    def test_wan_counters_grow(self):
        a = parsers.parse_wan_bytes(M.page(P["wan"]))
        b = parsers.parse_wan_bytes(M.page(P["wan"]))
        self.assertGreater(a[0], 1_000_000_000)
        self.assertGreaterEqual(b[0], a[0])

    def test_router_stats_never_expose_the_serial_number(self):
        page = M.page(P["info"])
        stats = parsers.parse_router_stats(page, M.page(P["optic"]))
        self.assertEqual(stats["model"], "HG8145V5 (simulated)")
        self.assertIn("rx_dbm", stats)
        self.assertEqual(stats["rx_ref"], [-27.0, -8.0])
        self.assertNotIn("DEMO-SERIAL", repr(stats))

    def test_connection(self):
        c = parsers.parse_conn(M.page(P["wan_cache"]), M.page(P["v6_cache"]))
        self.assertEqual((c["status"], c["ip"]), ("Connected", "203.0.113.45"))
        self.assertEqual(c["dns"], ["203.0.113.53", "203.0.113.54"])
        self.assertNotIn("demo-secret", repr(c))  # the PPP password in the page is never read

    def test_wifi_bands_and_channels(self):
        own = parsers.parse_wlan(M.page(P["wlan"]))
        self.assertEqual((own["2.4"]["channel"], own["5"]["channel"]), (1, 36))
        self.assertEqual((own["2.4"]["auto"], own["5"]["auto"]), (False, True))
        self.assertIn("sent", own["5"])
        nbrs = parsers.parse_neighbors(M.page(P["nbr"]))
        advice = parsers.channel_advice(nbrs, own)
        self.assertEqual(advice["2.4"]["best"], 1)
        self.assertFalse(advice["2.4"]["suggest"])
        self.assertEqual(advice["5"]["same"], 0)

    def test_usb(self):
        usb = parsers.parse_usb(M.page(P["usb"]), M.page(P["dlna"]))
        d = usb["drives"][0]
        self.assertEqual((d["name"], d["size"], d["fs"]), ("Demo", "32 GB", "exFAT"))
        self.assertFalse(usb["services"]["ftp"]["on"])
        self.assertTrue(parsers.has_usb_support(M.page(P["usb"])))
        self.assertFalse(parsers.has_usb_support("The requested URL was not found on this server."))

    def test_garbage_in_nothing_out(self):
        for fn in (parsers.parse_devices, parsers.parse_stations, parsers.parse_optic, parsers.parse_wlan, parsers.parse_neighbors):
            self.assertFalse(fn("<html>nothing here</html>"))
        self.assertIsNone(parsers.parse_wan_bytes(""))
        self.assertEqual(parsers.parse_conn("", ""), {})


if __name__ == "__main__":
    unittest.main()
