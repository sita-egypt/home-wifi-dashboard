"""A pretend Huawei HG8145-style router, so the dashboard can be tried (python server.py --demo) and tested
without a real one. Every name, address and number here is invented.

It speaks plain HTTP on localhost, accepts the login below, hands out pages in the same JavaScript-object
format as the real admin pages, and lets traffic counters grow over time.
"""
import base64
import http.server
import math
import random
import threading
import time
import urllib.parse

USER, PASSWORD = "admin", "demo-password"  # test credentials: not real, and only valid against this pretend router


def esc(s):  # the real router writes every non-alphanumeric character as \xNN
    return "".join(c if c.isalnum() else "\\x%02x" % ord(c) for c in str(s))


def obj(ctor, *args):
    return "new %s(%s)" % (ctor, ",".join('"%s"' % esc(a) for a in args))


# name, last MAC byte, LAN address, band port, kind of system, rssi, link down/up (Mbps), is flaky (comes and goes)
DEVICES = [
    ("Living-Room-TV", 1, "192.168.1.21", "SSID1", "linux", -58, 72, 72, False),
    ("Alex-Phone", 2, "192.168.1.22", "SSID5", "android-dhcp-14", -52, 390, 433, False),
    ("Work-Laptop", 3, "192.168.1.23", "SSID5", "MSFT 5.0", -66, 263, 585, False),
    ("Kids-Tablet", 4, "192.168.1.24", "SSID1", "android-dhcp-13", -74, 72, 65, False),
    ("", 5, "192.168.1.25", "SSID1", "", -48, 144, 144, False),  # a device with no name
    ("Guest-Phone", 6, "192.168.1.26", "SSID5", "iphone", -80, 175, 175, True),
]
NEIGHBORS = [  # ssid, channel, rssi
    ("Cafe-Net", 1, -90), ("Neighbour-A", 4, -72), ("Neighbour-B", 6, -84), ("Neighbour-C", 6, -91),
    ("Neighbour-D", 9, -76), ("Neighbour-E", 11, -70), ("Neighbour-F", 11, -88), ("Neighbour-5G", 52, -78),
]


def mac_of(last):
    return "02:00:5e:10:00:%02x" % last


class MockRouter:
    def __init__(self, user=USER, password=PASSWORD, has_optic=True, has_usb=True, has_wifi=True, speed_scale=1.0):
        self.user, self.password = user, password
        self.has_optic, self.has_usb, self.has_wifi = has_optic, has_usb, has_wifi
        self.scale = speed_scale
        self.lock = threading.Lock()
        self.t0 = self.last = time.time()
        self.rx, self.tx = 3_200_000_000, 450_000_000
        self.b24 = [150_000_000, 9_000_000]   # bytes sent to devices, bytes received (2.4 GHz)
        self.b5 = [740_000_000, 60_000_000]
        self.sid = None        # only the latest login is valid, like a real router
        self.logins = 0        # number of login attempts seen
        self.failed = 0
        self.httpd = None
        self.port = None

    # ---- simulation ----
    def _advance(self):
        with self.lock:
            now = time.time()
            dt, t = now - self.last, now - self.t0
            self.last = now
            down = (1.2e6 + 1.0e6 * math.sin(t / 17.0) + (random.random() < 0.05) * 3e6) * self.scale
            up = (0.18e6 + 0.12e6 * math.sin(t / 11.0 + 1) + (random.random() < 0.03) * 1e6) * self.scale
            self.rx += int(max(down, 0) * dt)
            self.tx += int(max(up, 0) * dt)
            self.b24[0] += int(down * dt * 0.25); self.b24[1] += int(up * dt * 0.2)
            self.b5[0] += int(down * dt * 0.75); self.b5[1] += int(up * dt * 0.8)

    def _online(self):
        t = int(time.time() - self.t0)
        return [d for d in DEVICES if not d[8] or t % 100 < 60]

    # ---- pages ----
    def page(self, path):
        if path == "/index.asp":
            return "<html><title>Home</title><body>Welcome</body></html>"
        if path == "/html/bbsp/waninfo/waninfo.asp":
            self._advance()
            return ("var IPWANStatistics = new Array(%s,null);\nvar PPPWANStatistics = new Array(%s,null);"
                    % (obj("WANStats", "InternetGatewayDevice.WANDevice.1.WANConnectionDevice.2.WANIPConnection.1.Stats", 0, 0, 0, 0, 0, 0, 0, 0),
                       obj("WANStats", "InternetGatewayDevice.WANDevice.1.WANConnectionDevice.1.WANPPPConnection.1.Stats",
                           self.tx // 1400, self.tx, 0, 0, self.rx // 1400, self.rx, 0, 0)))
        if path == "/html/bbsp/common/GetLanUserDevInfo.asp":
            online = [d[1] for d in self._online()]
            rows = []
            for name, last, ip, port, osname, rssi, ld, lu, flaky in DEVICES:
                rows.append(obj("USERDevice", "InternetGatewayDevice.LANDevice.1.X_HW_UserDev.%d" % last, ip, mac_of(last), port, "DHCP",
                                osname, "Online" if last in online else "Offline", "WIFI", "0:%02d" % (last * 7 % 60), name,
                                "1", "1", "0", "", "0", "83249", "0", "0"))
            return "function(){ return new Array(%s,null);}\nvar again = new Array(%s,null);" % (",".join(rows), ",".join(rows))
        if path == "/html/amp/wlaninfo/getassociateddeviceinfo.asp":
            rows = [obj("stAssociatedDevice", "InternetGatewayDevice.LANDevice.1.WLANConfiguration.%d.AssociatedDevice.%d" % (1 if d[3] == "SSID1" else 5, d[1]),
                        mac_of(d[1]).upper(), "4000", d[7], d[6], d[5], "-95", "40", "40", "11ac", "0", "0", "0", d[2], d[0], "1*1", "1", "1", "0", "0", "0")
                    for d in self._online()]
            return "function() {\n  return new Array(%s,null);\n}" % ",".join(rows)
        if path == "/html/ssmp/deviceinfo/deviceinfo.asp":
            return ("var deviceInfos = new Array(%s,null);\nvar cpuUsed = '%d%%';\nvar memUsed = '%d%%';\nvar NatSessionInfo = '%d / 16000';"
                    % (obj("stDeviceInfo", "InternetGatewayDevice.DeviceInfo", "DEMO-SERIAL-0000", "1.0", "V0R000", "HG8145V5 (simulated)", "DEMO"),
                       25 + int(10 * (1 + math.sin(time.time() / 9))), 54, 380 + random.randint(0, 60)))
        if path == "/html/amp/opticinfo/opticinfo.asp" and self.has_optic:
            return ("var opticInfos = new Array(%s,null);\nvar opticTxRxRef = '0.5 to 5.0dBm:-27.0 to -8.0dBm';"
                    % obj("stOpticInfo", "InternetGatewayDevice.X_HW_DEBUG.AMP.Optic", "ok", "2.30 ", "-21.%d" % random.randint(0, 9), "3312", "49", "10", "--", "--", "DEMO"))
        if path == "/html/bbsp/common/wan_list_cache_wan.asp":
            a = [""] * 57
            a[0], a[4], a[5], a[6], a[8] = "InternetGatewayDevice.WANDevice.1.WANConnectionDevice.1.WANPPPConnection.1", "02:00:5e:10:ff:0e", "Connected", "ERROR_NONE", "1_INTERNET_R_VID_10"
            a[12], a[13], a[14], a[15], a[18] = "Connected", "IP_Routed", "203.0.113.45", "198.51.100.1", "203.0.113.53,203.0.113.54"
            a[19], a[20] = "demo-user", "demo-secret"  # never read by the dashboard
            a[38], a[40] = "DEMO-EXCHANGE-01", str(5400 + int(time.time() - self.t0))
            return "function() { var obj = {}; obj.PPPWanList = new Array(%s,null); return obj; }" % obj("WanPPP", *a)
        if path == "/html/bbsp/common/wan_list_cache_wanipv6.asp":
            return "function() { var obj = {}; obj.IPv6WanInfoList = new Array(%s,null); return obj; }" % obj("IPv6WanInfo", "InternetGatewayDevice.WANDevice.1.X_HW_ShowInterface.1", "WAN", "Connecting", "PPPoE")
        if path == "/html/amp/wlaninfo/wlaninfo.asp" and self.has_wifi:
            self._advance()
            w = lambda n, ssid, ch, std, auto: obj("stWlan", "InternetGatewayDevice.LANDevice.1.WLANConfiguration.%d" % n, "1", "ath%d" % n, ssid, "11i", "None", "None",
                                                  "TKIPEncryption", "PSKAuthentication", "AESEncryption", "PSKAuthentication", "TKIPandAESEncryption", "PSKAuthentication",
                                                  ch, "x", std, "XX", "1", "100", "1", "0", "1", "3", auto)
            p = lambda n, v: obj("stPacketInfo", "InternetGatewayDevice.LANDevice.1.WLANConfiguration.%d" % n, v[0], v[0] // 1400, v[1], v[1] // 1400)
            return "new Array(%s,\n%s,\n%s,\n%s,null);" % (w(1, "Demo-Home", 1, "11bgn", "0"), w(5, "Demo-Home-5G", 36, "11ac", "1"), p(1, self.b24), p(5, self.b5))
        if path == "/html/amp/wlaninfo/getneighbourAPinfo.asp" and self.has_wifi:
            rows = [obj("stNeighbourAP", "InternetGatewayDevice.LANDevice.1.WiFi.Radio.%d.X_HW_NeighborAP.%d" % (2 if ch > 14 else 1, i), ssid,
                        "aa:bb:cc:00:00:%02x" % i, "AP", ch, rssi, "-90", "1", "100", "WPA2-PSK-AES", "11b/g/n", "130")
                    for i, (ssid, ch, rssi) in enumerate(NEIGHBORS, 1)]
            return "function() {\n  return new Array(%s,null);\n}" % ",".join(rows)
        if path == "/html/ssmp/usbftp/usbhost.asp" and self.has_usb:
            return ("var UsbDevice = new Array(%s,null);\nvar FtpSrvCfgs = new Array(%s,null);\nvar stUsbInfo = new Array(%s,null);\nvar SFTPSrvInfoList = new Array(%s,null);"
                    % (obj("stUSBDevice", "InternetGatewayDevice.X_HW_UsbInterface.X_HW_UsbStorageDevice", "/mnt/usb/usb-0000-DEMO_1|"),
                       obj("stFtpSrvCfg", "InternetGatewayDevice.X_HW_ServiceManage", "0", "root", "990", "/mnt/usb/usb-0000-DEMO_1", "0"),
                       obj("stUsbInfo", "/mnt/usb/usb-0000-DEMO_1", "Demo_32GB_EXFAT"),
                       obj("stSFTPSrvCfg", "InternetGatewayDevice.X_HW_SFTP.X_HW_SFTP_ServerInfo", "0", "8022", "0", "0", "1", "86400", "0", "300")))
        if path == "/html/ssmp/dlna/dlna.asp" and self.has_usb:
            return "var d = new Array(%s,null);" % obj("stDlnaService", "InternetGatewayDevice.X_HW_DLNA", "0", "1")
        return None

    # ---- HTTP ----
    def start(self, port=0):
        mock = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, text, cookie=None):
                body = text.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(body)

            LOGIN = "<html><form><input id='txt_Password' type='password'><script>var u='/asp/GetRandCount.asp';</script></form></html>"

            def _authed(self):
                return mock.sid is not None and ("sid=%s" % mock.sid) in self.headers.get("Cookie", "")

            def do_POST(self):
                path = urllib.parse.urlparse(self.path).path
                n = int(self.headers.get("Content-Length") or 0)
                form = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
                if path == "/asp/GetRandCount.asp":
                    return self._send(200, "﻿" + "%06d" % random.randint(0, 999999))
                if path == "/login.cgi":
                    mock.logins += 1
                    user = (form.get("UserName") or [""])[0]
                    pw = base64.b64decode((form.get("PassWord") or [""])[0] or "").decode("utf-8", "replace")
                    if user == mock.user and pw == mock.password:
                        mock.sid = "s%d" % random.randint(10 ** 6, 10 ** 7)
                        return self._send(200, "<html>ok</html>", "Cookie=sid=%s; path=/" % mock.sid)
                    mock.failed += 1
                    return self._send(200, self.LOGIN)
                self.do_GET()

            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path
                if path == "/":
                    return self._send(200, self.LOGIN)
                if not self._authed():
                    return self._send(200, self.LOGIN)
                text = mock.page(path)
                if text is None:
                    return self._send(404, "The requested URL was not found on this server.")
                self._send(200, text)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.port

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.port


if __name__ == "__main__":
    m = MockRouter()
    print("Pretend router on", m.url if m.start(8081) else "", "- login admin /", PASSWORD)
    threading.Event().wait()
