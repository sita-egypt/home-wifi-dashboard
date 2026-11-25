"""Home Wi-Fi Dashboard: a small local server that reads your router's admin pages and shows them as a live dashboard.

    python server.py            start (first run opens the setup wizard)
    python server.py --setup    open the setup wizard again
    python server.py --demo     try it with a pretend router (no router or password needed)

Python 3.8+ and nothing to install. It listens on this PC only (127.0.0.1), and only serves the files in web/.
"""
import argparse
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from collections import deque
from pathlib import Path

import config
import extras
import features
import parsers
import routerclient
from routerclient import Router, RouterError

VERSION = "1.0.0"
WEB = config.ROOT / "web"
STATIC = {"/dashboard.html": ("dashboard.html", "text/html; charset=utf-8"), "/setup": ("setup.html", "text/html; charset=utf-8"),
          "/setup.html": ("setup.html", "text/html; charset=utf-8"), "/icon.png": ("icon.png", "image/png"),
          "/favicon.ico": ("icon.png", "image/png")}
NOW = lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ---------- small helpers ----------
def no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def default_gateway():
    """The address of the router this PC uses for the internet (a good guess for the setup wizard)."""
    try:
        if os.name == "nt":
            out = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True, errors="replace",
                                 timeout=6, creationflags=no_window()).stdout
            best = None
            for line in out.splitlines():
                p = line.split()
                if len(p) >= 5 and p[0] == "0.0.0.0" and p[1] == "0.0.0.0" and parsers.IP_RE.match(p[2]):
                    metric = int(p[4]) if p[4].isdigit() else 9999
                    if best is None or metric < best[0]:
                        best = (metric, p[2])
            return best[1] if best else None
        out = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", out)
        return m.group(1) if m else None
    except Exception:
        return None


def local_ip(toward):
    """This PC's address on the network that leads to `toward` (used to mark your own PC in the device list)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((toward, 9))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def create_shortcut():
    """A desktop shortcut to Start Dashboard.cmd with the dashboard icon. Returns (ok, message)."""
    if os.name != "nt":
        return False, "Desktop shortcuts are only created on Windows."
    ps = ("$d=[Environment]::GetFolderPath('Desktop');"
          "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Home Wi-Fi Dashboard.lnk'));"
          "$s.TargetPath=$env:WD_TARGET;$s.WorkingDirectory=$env:WD_DIR;$s.IconLocation=$env:WD_ICON;"
          "$s.Description='Home Wi-Fi Dashboard';$s.Save()")
    env = dict(os.environ, WD_TARGET=str(config.ROOT / "Start Dashboard.cmd"), WD_DIR=str(config.ROOT),
               WD_ICON=str(config.ROOT / "assets" / "wifi-dashboard.ico"))
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True,
                           text=True, timeout=20, creationflags=no_window())
        return (r.returncode == 0), ("" if r.returncode == 0 else (r.stderr or "PowerShell failed")[:200])
    except Exception as e:
        return False, str(e)[:200]


# ---------- device names you chose ----------
NAMES_LOCK = threading.Lock()
KINDS = {"phone", "tablet", "laptop", "desktop", "tv", "console", "router", "device"}


def load_names():
    d = config.read_json(config.DATA / "devices.json", {})
    return d if isinstance(d, dict) else {}


def rename_device(mac, name, kind=None):
    with NAMES_LOCK:
        data = load_names()
        entry = data.get(mac) if isinstance(data.get(mac), dict) else {}
        if name:
            entry["name"] = name
        else:
            entry.pop("name", None)  # empty means: go back to the name the router gives it
        if kind in KINDS:
            entry["kind"] = kind
        data[mac] = entry
        config.write_json(config.DATA / "devices.json", data)
        return data


def trust_devices(macs):
    """Mark devices as yours, so they are not flagged as new."""
    with NAMES_LOCK:
        data = load_names()
        for m in macs:
            data.setdefault(m, {})
        config.write_json(config.DATA / "devices.json", data)


# ---------- usage totals ----------
class Usage:
    """Whole-home totals from the router's internet-line byte counters. Session = since the server started;
    days are saved to usage.json. Bytes moved while the server was off are added to today when it starts again
    (unless the router restarted in between, which resets its counters)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.path = config.DATA / "usage.json"
        self.session = {"down": 0, "up": 0, "since": NOW()}
        saved = config.read_json(self.path, {})
        self.days = saved.get("days", {}) if isinstance(saved, dict) else {}
        self.last = saved.get("last") if isinstance(saved, dict) else None
        self.first = self.last is not None
        self.saved_at = 0

    def add(self, rx, tx):
        with self.lock:
            if self.last is None:
                self.last = [rx, tx]
                return
            d_rx = rx - self.last[0] if rx >= self.last[0] else rx  # counters going backwards = the router restarted
            d_tx = tx - self.last[1] if tx >= self.last[1] else tx
            self.last = [rx, tx]
            day = self.days.setdefault(time.strftime("%Y-%m-%d"), {"down": 0, "up": 0})
            day["down"] += d_rx
            day["up"] += d_tx
            if self.first:
                self.first = False
            else:
                self.session["down"] += d_rx
                self.session["up"] += d_tx
            if time.time() - self.saved_at > 30:
                self.save()

    def save(self):
        keep = dict(sorted(self.days.items())[-60:])
        config.write_json(self.path, {"days": keep, "last": self.last})
        self.saved_at = time.time()

    def snapshot(self):
        with self.lock:
            days = sorted(self.days.items())[-7:]
            return {"session": dict(self.session), "today": dict(self.days.get(time.strftime("%Y-%m-%d"), {"down": 0, "up": 0})),
                    "days": [dict({"date": k}, **v) for k, v in days]}


# ---------- speed test ----------
def measure(url, upload_bytes=0):
    """Mbps for one Cloudflare transfer (a download when upload_bytes is 0)."""
    data = b"\0" * upload_bytes if upload_bytes else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "home-wifi-dashboard"})
    t0, n = time.time(), 0
    with urllib.request.urlopen(req, timeout=60) as r:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            n += len(chunk)
    secs = time.time() - t0
    return round((upload_bytes or n) * 8 / secs / 1e6, 1) if secs > 0 else None


# ---------- runtime: the pollers for the features that are switched on ----------
class Runtime:
    def __init__(self):
        self.state = {}
        self.cfg = None
        self.stop = threading.Event()
        self.threads = []
        self.router = None
        self.own_ip_override = None  # demo mode pretends to be one of the devices

    def running(self):
        return self.cfg is not None and not self.stop.is_set()

    def stop_all(self):
        self.stop.set()
        for t in self.threads:
            t.join(timeout=4)
        self.threads = []
        self.cfg = None

    def start(self, cfg):
        self.stop_all()
        F = cfg["features"]
        self.cfg = cfg
        self.state = {"ok": False, "error": "Starting...", "updated": None, "rx_mbps": None, "tx_mbps": None,
                      "devices": [], "router_ms": None, "series": []}
        self.stop = threading.Event()
        extras.init(log=F["log"], alerts=F["alerts"])
        self.router = Router(cfg["router_url"], cfg["username"], config.get_password())
        st, stop = self.state, self.stop
        usage = Usage() if F["usage"] else None
        jobs = [("poll", lambda: self.poll_loop(st, stop, cfg, usage))]
        if F["quality"]:
            jobs.append(("ping", lambda: self.ping_loop(st, stop, cfg)))
        if F["speedtest"]:
            jobs.append(("speedtest", lambda: self.speedtest_loop(st, stop, cfg)))
        if any(F[k] for k in ("health", "connection", "wifi", "usb")):
            slow = extras.SlowPoller(self.router, st, F)
            jobs.append(("slow", lambda: slow.loop(stop)))
        for name, fn in jobs:
            t = threading.Thread(target=fn, name=name, daemon=True)
            t.start()
            self.threads.append(t)
        extras.add_event("info", "Dashboard started", "info")

    # --- the main poll: internet traffic and devices, every few seconds ---
    def poll_loop(self, st, stop, cfg, usage):
        router, poll = self.router, cfg["poll_seconds"]
        watch = extras.DeviceWatch()
        series, prev, own_ip = deque(maxlen=150), None, None
        while not stop.is_set():
            t0 = time.time()
            try:
                nums = parsers.parse_wan_bytes(router.page(routerclient.PAGES["wan"]))
                router_ms = round((time.time() - t0) * 1000)
                rx_mbps = tx_mbps = None
                if nums:
                    rx, tx = nums
                    now = time.time()
                    if prev and rx >= prev[1] and tx >= prev[2] and now > prev[0]:
                        dt = now - prev[0]
                        rx_mbps = round((rx - prev[1]) * 8 / dt / 1e6, 2)
                        tx_mbps = round((tx - prev[2]) * 8 / dt / 1e6, 2)
                    prev = (now, rx, tx)
                    if usage:
                        usage.add(rx, tx)
                        st["usage"] = usage.snapshot()
                devs = parsers.parse_devices(router.page(routerclient.PAGES["devices"]))
                try:
                    stations = parsers.parse_stations(router.page(routerclient.PAGES["stations"]))
                except RouterError:
                    stations = {}
                if own_ip is None:
                    own_ip = self.own_ip_override or local_ip(router.host)
                seen = watch.step(devs, load_names())
                for d in devs:
                    d.update(stations.get(d["mac"], {}))
                    d["first_seen"] = (seen.get(d["mac"]) or {}).get("first")
                    d["self"] = bool(own_ip) and d["ip"] == own_ip
                st["devices"] = devs
                if rx_mbps is not None:
                    series.append({"t": NOW(), "rx": rx_mbps, "tx": tx_mbps})
                st.update(ok=True, error=None, error_kind=None, updated=NOW(), rx_mbps=rx_mbps, tx_mbps=tx_mbps,
                          router_ms=router_ms, series=list(series), wan_parsed=bool(nums))
            except RouterError as e:  # keep the last good numbers, flag them as stale
                st.update(ok=False, error=e.message, error_kind=e.kind)
            except Exception as e:
                st.update(ok=False, error=str(e)[:200], error_kind="other")
            stop.wait(max(0.2, poll - (time.time() - t0)))

    # --- ping, packet loss, jitter, outages ---
    def ping_loop(self, st, stop, cfg):
        mon, recent, poll = extras.PingMonitor(), deque(maxlen=150), cfg["poll_seconds"]
        while not stop.is_set():
            t0 = time.time()
            net, rtr = extras.ping_ms("1.1.1.1"), extras.ping_ms(self.router.host)
            if net is not None:
                recent.append(net)
            mon.step(net)
            q = mon.stats()
            st.update(ping_net=net, ping_router=rtr, ping_series=list(recent), ping_loss=q["loss"],
                      ping_jitter=q["jitter"], internet_down=q["down"])
            stop.wait(max(0.2, poll - (time.time() - t0)))

    # --- automatic speed tests: the router does not know the plan speed, so measure the line ---
    def speedtest_loop(self, st, stop, cfg):
        path = config.DATA / "history.json"
        hist = config.read_json(path, [])
        hist = [h for h in hist if isinstance(h, dict) and h.get("down")] if isinstance(hist, list) else []
        if hist:
            st.update(cap_down=hist[-1]["down"], cap_up=hist[-1]["up"], cap_time=hist[-1]["t"], speed_history=hist[-48:])
        if stop.wait(20):
            return
        while not stop.is_set():
            try:
                down = measure("https://speed.cloudflare.com/__down?bytes=50000000")
                up = measure("https://speed.cloudflare.com/__up", upload_bytes=15000000)
                ts = NOW()
                hist.append({"t": ts, "down": down, "up": up, "ping": st.get("ping_net")})
                hist = hist[-96:]
                config.write_json(path, hist)
                st.update(cap_down=down, cap_up=up, cap_time=ts, cap_error=None, speed_history=hist[-48:])
            except Exception as e:
                st.update(cap_error=str(e)[:120])
            stop.wait(cfg["speedtest_minutes"] * 60)


RT = Runtime()


# ---------- setup wizard backend ----------
class Setup:
    """Test-connection and save, with a brake on repeated failed logins (routers lock you out after a few)."""
    lock = threading.Lock()
    last_try = 0.0
    fails = 0
    blocked_until = 0.0
    last = {}          # result of the last successful test: url, user, model, devices

    @classmethod
    def candidates(cls, raw):
        """A bare address gets https first and then http (routers differ); an explicit scheme is used as given."""
        raw = (raw or "").strip()
        if not raw:
            raise ValueError("Enter your router's address, for example 192.168.1.1")
        if "://" in raw:
            return [raw]
        return ["https://" + raw, "http://" + raw]

    @classmethod
    def test(cls, body):
        user = str(body.get("username") or "admin").strip()[:64]
        raw = str(body.get("url") or "")
        try:
            urls = cls.candidates(raw)
            for u in urls:
                _, host, _ = routerclient.parse_url(u)
                if not routerclient.is_local_host(host):
                    return 400, {"ok": False, "kind": "address", "error": "That address isn't on your own network. A router's admin "
                                 "page lives at an address like 192.168.1.1, and the password is only ever sent there."}
        except ValueError as e:
            return 400, {"ok": False, "kind": "address", "error": str(e)}
        pw = str(body.get("password") or "")
        saved = config.load()
        if not pw and config.has_password() and routerclient.parse_url(saved["router_url"] or urls[0])[1] == routerclient.parse_url(urls[0])[1] \
                and (saved.get("username") or "admin") == user:
            pw = config.get_password()  # blank password in the wizard means: keep the saved one
        if not pw:
            return 400, {"ok": False, "kind": "login", "error": "Enter the router password."}
        with cls.lock:
            now = time.time()
            if now < cls.blocked_until:
                return 429, {"ok": False, "kind": "wait", "error": "Three wrong logins in a row. Wait %d seconds before trying again so "
                             "the router doesn't lock you out." % (cls.blocked_until - now + 1)}
            if now - cls.last_try < 3:
                return 429, {"ok": False, "kind": "wait", "error": "One moment, then try again."}
            cls.last_try = now
            first_error = None
            for u in urls:
                try:
                    r = Router(u, user, pw)
                    r.login(force=True)
                    result = features.detect(r)
                    cls.fails = 0
                    cls.last = {"url": r.base, "user": user, "model": result["model"], "devices": result["devices"]}
                    return 200, {"ok": True, "url": r.base, "model": result["model"], "firmware": result["firmware"],
                                 "features": result["features"], "device_count": len(result["devices"])}
                except RouterError as e:
                    first_error = first_error or e
                    if e.kind not in ("unreachable", "tls"):
                        break  # the router answered: trying the other scheme won't help
            e = first_error
            if e.kind == "login":
                cls.fails += 1
                if cls.fails >= 3:
                    cls.blocked_until, cls.fails = time.time() + 120, 0
            return 200, {"ok": False, "kind": e.kind, "error": e.message}

    @classmethod
    def save(cls, body):
        try:
            scheme, host, port = routerclient.parse_url(str(body.get("url") or ""))
        except ValueError as e:
            return 400, {"ok": False, "error": str(e)}
        if not routerclient.is_local_host(host):
            return 400, {"ok": False, "error": "That address isn't on your own network."}
        url = "%s://%s:%s" % (scheme, host, port)
        if cls.last.get("url") and routerclient.parse_url(cls.last["url"])[1:] == (host, port):
            url = cls.last["url"]
        cfg = config.load()
        pw = str(body.get("password") or "")
        if pw:
            config.set_password(pw)
        elif not config.has_password():
            return 400, {"ok": False, "error": "Enter the router password first."}
        cfg.update(router_url=url, username=str(body.get("username") or "admin").strip()[:64])
        cfg["features"] = features.clean(body.get("features"))
        try:
            m = int(body.get("speedtest_minutes", cfg["speedtest_minutes"]))
        except (TypeError, ValueError):
            m = 30
        cfg["speedtest_minutes"] = m if m in features.SPEEDTEST_CHOICES else 30
        if cls.last.get("model") and cls.last.get("url") == url:
            cfg["router_model"] = cls.last["model"]
        out = {"ok": True}
        if body.get("trust_current") and cls.last.get("url") == url:
            trust_devices(cls.last.get("devices", []))
        if body.get("desktop_shortcut"):
            out["shortcut"], out["shortcut_error"] = create_shortcut()
        config.save(cfg)
        RT.start(config.load())
        return 200, out

    @classmethod
    def forget_cert(cls, body):
        try:
            _, host, port = routerclient.parse_url(str(body.get("url") or ""))
        except ValueError as e:
            return 400, {"ok": False, "error": str(e)}
        path = config.DATA / "router.pin"
        pins = config.read_json(path, {})
        pins.pop("%s:%s" % (host, port), None)
        config.write_json(path, pins)
        return 200, {"ok": True}


# ---------- HTTP ----------
class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "HomeWifiDashboard/" + VERSION
    port = 0

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def _host_ok(self):
        # Only answer requests addressed to this PC by name or IP. Blocks "DNS rebinding", where a web page tricks
        # your browser into talking to this local server under another name.
        host = self.headers.get("Host", "")
        if host in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port):
            return True
        self._send(403, b"Forbidden host", "text/plain")
        return False

    def do_GET(self):
        if not self._host_ok():
            return
        path = urllib.parse.urlparse(self.path).path
        configured = config.is_configured()
        if path == "/":
            if not configured:
                return self._send(302, b"", "text/plain", {"Location": "/setup"})
            path = "/dashboard.html"
        if path in STATIC:
            name, ctype = STATIC[path]
            try:
                return self._send(200, (WEB / name).read_bytes(), ctype)
            except OSError:
                return self._send(404, b"Not found", "text/plain")
        if path == "/api/live":
            if not configured or not RT.running():
                return self.send_json({"configured": configured, "ok": False, "error": "Not set up yet." if not configured else "Starting..."})
            cfg = RT.cfg
            return self.send_json(dict(RT.state, configured=True, features=cfg["features"], names=load_names(),
                                       events=extras.events_snapshot() if cfg["features"]["log"] else [],
                                       router_model=cfg.get("router_model"), speedtest_minutes=cfg["speedtest_minutes"]))
        if path == "/api/config":
            cfg = config.load()
            return self.send_json({"configured": configured, "version": VERSION, "router_url": cfg["router_url"],
                                   "username": cfg["username"], "has_password": config.has_password(), "features": cfg["features"],
                                   "speedtest_minutes": cfg["speedtest_minutes"], "speedtest_choices": features.SPEEDTEST_CHOICES,
                                   "gateway": default_gateway(), "is_windows": os.name == "nt", "feature_list": features.FEATURES,
                                   "model": cfg.get("router_model")})
        self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        if not self._host_ok():
            return
        # JSON only (a web page on another site cannot send that without permission), same-origin only
        origin = self.headers.get("Origin", "")
        if "application/json" not in self.headers.get("Content-Type", "") or (
                origin and origin not in ("http://127.0.0.1:%d" % self.port, "http://localhost:%d" % self.port)):
            return self._send(403, b"Forbidden", "text/plain")
        path = urllib.parse.urlparse(self.path).path
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 16384)
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("expected an object")
        except Exception:
            return self.send_json({"ok": False, "error": "Bad request"}, 400)
        try:
            if path == "/api/rename":
                mac = str(body.get("mac", "")).lower().strip()
                if not parsers.MAC_RE.match(mac):
                    return self.send_json({"error": "bad MAC"}, 400)
                name = re.sub(r"[\x00-\x1f<>]", "", str(body.get("name", ""))).strip()[:40]
                kind = str(body.get("kind", "")).lower().strip() or None
                return self.send_json({"names": rename_device(mac, name, kind)})
            if path == "/api/setup/test":
                code, out = Setup.test(body)
            elif path == "/api/setup/save":
                code, out = Setup.save(body)
            elif path == "/api/setup/forget-cert":
                code, out = Setup.forget_cert(body)
            else:
                return self._send(404, b"Not found", "text/plain")
            self.send_json(out, code)
        except Exception as e:  # never leak a stack trace, and never echo anything that could hold the password
            self.send_json({"ok": False, "error": "Something went wrong: %s" % type(e).__name__}, 500)


class DashboardServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, address reuse lets a second copy bind the same port silently (two servers then fight over the
    # router's single login), so it is off there and a second start fails cleanly and opens the running one.
    allow_reuse_address = os.name != "nt"


def start_demo():
    """A pretend router, a temporary data folder and every feature on (except the ones that need the internet)."""
    import mock_router
    config.DATA = Path(tempfile.mkdtemp(prefix="wifidash-demo-"))
    mock = mock_router.MockRouter()
    mock.start()
    cfg = config.defaults()
    cfg.update(router_url=mock.url, username=mock_router.USER, router_model="HG8145V5 (simulated)")
    cfg["features"] = dict(features.defaults(), speedtest=False, alerts=False)
    config.set_password(mock_router.PASSWORD)
    config.save(cfg)
    trust_devices([mock_router.mac_of(d[1]) for d in mock_router.DEVICES if d[0] != "Guest-Phone"])
    RT.own_ip_override = "192.168.1.23"
    return mock


def main():
    ap = argparse.ArgumentParser(description="Home Wi-Fi Dashboard")
    ap.add_argument("--port", type=int, help="port to listen on (default: from settings, 5173)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the dashboard in the browser")
    ap.add_argument("--setup", action="store_true", help="open the setup wizard")
    ap.add_argument("--demo", action="store_true", help="try the dashboard with a pretend router")
    args = ap.parse_args()

    if args.demo:
        start_demo()
        print("Demo mode: a pretend router with invented devices. Nothing is saved to your real settings.")
    cfg = config.load()
    port = args.port or cfg["port"]
    Handler.port = port
    try:
        httpd = DashboardServer(("127.0.0.1", port), Handler)
    except OSError as e:
        try:  # maybe it is already running: just open it
            urllib.request.urlopen("http://127.0.0.1:%d/api/config" % port, timeout=2).read()
            print("The dashboard is already running at http://127.0.0.1:%d/ - opening it." % port)
            if not args.no_browser:
                webbrowser.open("http://127.0.0.1:%d/%s" % (port, "setup" if args.setup else ""))
            return 0
        except Exception:
            pass
        print("Could not start on port %d (%s)." % (port, e.strerror or e))
        print("Another program may be using it, or Windows has reserved it. Try another port:  python server.py --port 5200")
        return 1
    if config.is_configured():
        RT.start(cfg)
        print("Dashboard: http://127.0.0.1:%d/  (reading your router every %ds; close this window to stop)" % (port, cfg["poll_seconds"]))
    else:
        print("First run: opening the setup wizard at http://127.0.0.1:%d/setup" % port)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open("http://127.0.0.1:%d/%s" % (port, "setup" if args.setup else ""))).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        RT.stop_all()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
