"""Monitoring that runs alongside the main poll: events and alerts, ping quality, joins/leaves, and the
slower router reads (health, connection, Wi-Fi, USB). Each part only runs when its feature is switched on."""
import os
import re
import statistics
import subprocess
import threading
import time
from collections import deque

import config
import parsers

_lock = threading.Lock()
NOW = lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z")
EVENTS = deque(maxlen=500)
FLAGS = {"log": True, "alerts": True}
_last_alert = {}


def _p(name):
    return config.DATA / name


def init(log=True, alerts=True):
    """Call once when the server (re)starts."""
    FLAGS.update(log=bool(log), alerts=bool(alerts))
    _last_alert.clear()
    EVENTS.clear()
    if log:
        EVENTS.extend(config.read_json(_p("events.json"), [])[-500:])


# ---------- events and desktop alerts ----------
def notify(title, body, key, every=600):
    """Windows pop-up, at most once per `key` every `every` seconds. Text goes in through environment variables,
    never through the command line, so nothing in an event text can run as code."""
    if os.name != "nt" or not FLAGS["alerts"] or time.time() - _last_alert.get(key, 0) < every:
        return
    _last_alert[key] = time.time()
    ps = (
        "$x=[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]::"
        "GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$t=$x.GetElementsByTagName('text');$t.Item(0).AppendChild($x.CreateTextNode($env:WD_T))|Out-Null;"
        "$t.Item(1).AppendChild($x.CreateTextNode($env:WD_B))|Out-Null;"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                         env=dict(os.environ, WD_T=title[:80], WD_B=body[:200]),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def add_event(kind, text, level="info", alert=None, **extra):
    """kind: outage | loss | reconnect | join | leave | router | info.  level: info | warn | bad | good."""
    if FLAGS["log"]:
        with _lock:
            EVENTS.append(dict({"t": NOW(), "kind": kind, "level": level, "text": text}, **extra))
            config.write_json(_p("events.json"), list(EVENTS))
    if alert:
        notify("Home Wi-Fi Dashboard", text, alert)


def events_snapshot(n=60):
    with _lock:
        return list(EVENTS)[-n:][::-1]


def fmt_dur(s):
    s = int(s)
    if s < 60:
        return "%d s" % s
    if s < 3600:
        return "%d min %d s" % (s // 60, s % 60)
    return "%d h %d min" % (s // 3600, s % 3600 // 60)


# ---------- ping ----------
def ping_ms(target, timeout=1):
    """One ping with the system ping command; milliseconds, or None if there was no reply."""
    if os.name == "nt":
        cmd, flags = ["ping", "-n", "1", "-w", str(timeout * 1000), target], getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        cmd, flags = ["ping", "-c", "1", "-W", str(timeout), target], 0
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout + 2,
                             creationflags=flags).stdout
    except Exception:
        return None
    m = re.search(r"[=<]\s*(\d+(?:\.\d+)?)\s*ms", out)  # "time=12ms", "time<1ms", and localised words like "Zeit=12ms"
    return int(round(float(m.group(1)))) if m else None


class PingMonitor:
    """Packet loss and jitter over the last 150 pings (5 minutes at 2 s). An outage starts after 3 failed pings in a
    row that a second server also fails to answer, and ends with the first good ping."""

    def __init__(self, ping=ping_ms, second_host="8.8.8.8"):
        self.ping, self.second = ping, second_host
        self.ok, self.vals = deque(maxlen=150), deque(maxlen=150)
        self.fail_run, self.outage_start, self.loss_spell = 0, None, None

    def step(self, net):
        self.ok.append(net is not None)
        if net is not None:
            self.vals.append(net)
            if self.outage_start is not None:
                secs = round(time.time() - self.outage_start)
                add_event("outage", "Internet back after %s" % fmt_dur(secs), "good", alert="outage-end", duration=secs)
                self.outage_start = None
            self.fail_run = 0
        else:
            self.fail_run += 1
            if self.fail_run == 3 and self.outage_start is None and self.ping(self.second) is None:
                self.outage_start = time.time()
                add_event("outage", "Internet down", "bad", alert="outage")
        # a spell of packet loss: at least 10% of the last 30 pings lost; it ends below 3%
        recent = list(self.ok)[-30:]
        loss30 = 100.0 * recent.count(False) / len(recent) if recent else 0
        if self.outage_start is None:
            if self.loss_spell is None and len(recent) >= 30 and loss30 >= 10:
                self.loss_spell = time.time()
                add_event("loss", "Packet loss %.0f%%" % loss30, "warn", alert="loss")
            elif self.loss_spell is not None and loss30 < 3:
                secs = round(time.time() - self.loss_spell)
                add_event("loss", "Packet loss cleared after %s" % fmt_dur(secs), "good", duration=secs)
                self.loss_spell = None

    def stats(self):
        n = len(self.ok)
        loss = round(100.0 * list(self.ok).count(False) / n, 1) if n else None
        v = list(self.vals)
        jitter = round(statistics.mean(abs(a - b) for a, b in zip(v, v[1:])), 1) if len(v) > 2 else None
        return {"loss": loss, "jitter": jitter, "down": self.outage_start is not None}


# ---------- devices joining and leaving ----------
class DeviceWatch:
    def __init__(self):
        self.seen = config.read_json(_p("seen.json"), {})  # mac -> {"first": time, "last": time}
        self.online = None
        self.saved_at = 0

    def step(self, devs, names):
        now = NOW()
        online = {d["mac"]: d for d in devs if d.get("status") != "Offline"}
        for mac in online:
            self.seen.setdefault(mac, {"first": now})["last"] = now
        if self.online is not None:
            label = lambda mac, d: (names.get(mac) or {}).get("name") or d.get("name") or mac
            for mac, d in online.items():
                if mac not in self.online:
                    known = mac in names
                    add_event("join", "%s joined%s" % (label(mac, d), "" if known else " (new device)"),
                              "info" if known else "warn", mac=mac, alert=None if known else "new-" + mac)
            for mac, d in self.online.items():
                if mac not in online:
                    add_event("leave", "%s left" % label(mac, d), "info", mac=mac)
        self.online = online
        if time.time() - self.saved_at > 60:
            config.write_json(_p("seen.json"), self.seen)
            self.saved_at = time.time()
        return self.seen


# ---------- slower router reads ----------
class SlowPoller:
    """Every 15 s: router health, internet connection and Wi-Fi bands. USB every minute. Neighbouring
    networks every 10 minutes (the router scans for about 5 s). Only features that are switched on are read."""

    def __init__(self, router, state, feats):
        import routerclient
        self.r, self.S, self.F, self.P = router, state, feats, routerclient.PAGES
        self.prev_uptime = self.prev_ip = self.prev_band = None
        self.band_session = {"2.4": {"down": 0, "up": 0}, "5": {"down": 0, "up": 0}}
        self.usb_at = self.nbr_at = 0
        self.bad = {}

    def gauge_alerts(self, R):
        rules = [("temp", R.get("temp"), lambda v: v > 70, "Router too hot: %.0f °C", "Router temperature"),
                 ("cpu", R.get("cpu"), lambda v: v > 80, "Router CPU overloaded: %.0f%%", "Router CPU"),
                 ("mem", R.get("mem"), lambda v: v > 85, "Router memory almost full: %.0f%%", "Router memory"),
                 ("fiber", R.get("rx_dbm"), lambda v: v < -26, "Weak fiber signal: %.1f dBm", "Fiber signal")]
        for key, val, is_bad, say, name in rules:
            if val is None:
                continue
            bad = is_bad(val)
            if bad and not self.bad.get(key):
                add_event("router", say % val, "bad", alert="gauge-" + key)
            elif not bad and self.bad.get(key):
                add_event("router", name + " back to normal", "good")
            self.bad[key] = bad

    def step(self):
        S, F, page = self.S, self.F, self.r.page
        # router health (and the NAT session count the connection card shows)
        if F.get("health") or F.get("connection"):
            R = parsers.parse_info(page(self.P["info"]))
            if F.get("health"):
                R.update(parsers.parse_optic(page(self.P["optic"])))
                self.gauge_alerts(R)
            S["router"] = R
        # internet connection
        if F.get("connection"):
            conn = parsers.parse_conn(page(self.P["wan_cache"]), page(self.P["v6_cache"]))
            if conn:
                up = conn.get("uptime")
                if self.prev_uptime is not None and up is not None and up < self.prev_uptime:
                    extra = " (new IP address)" if conn.get("ip") != self.prev_ip else ""
                    add_event("reconnect", "Internet line reconnected" + extra, "warn", alert="reconnect")
                if conn.get("status") and conn["status"] != "Connected" and (S.get("conn") or {}).get("status") == "Connected":
                    add_event("outage", "Router reports internet %s" % conn["status"], "bad", alert="wan-status")
                self.prev_uptime, self.prev_ip = up, conn.get("ip")
                conn["checked"] = NOW()
                S["conn"] = conn
        now = time.time()
        # Wi-Fi: own channels and per-band traffic, neighbouring networks, crowding
        if F.get("wifi"):
            own = parsers.parse_wlan(page(self.P["wlan"]))
            if self.prev_band:
                dt = now - self.prev_band[0]
                for b, v in own.items():
                    p = self.prev_band[1].get(b)
                    if p and "sent" in v and v["sent"] >= p["sent"] and v["recv"] >= p["recv"] and dt > 0:
                        dd, du = v["sent"] - p["sent"], v["recv"] - p["recv"]  # bytes sent to devices = their download
                        v["down_mbps"], v["up_mbps"] = round(dd * 8 / dt / 1e6, 2), round(du * 8 / dt / 1e6, 2)
                        self.band_session[b]["down"] += dd
                        self.band_session[b]["up"] += du
            self.prev_band = (now, dict((b, {"sent": v.get("sent", 0), "recv": v.get("recv", 0)}) for b, v in own.items()))
            for b, v in own.items():
                v["session"] = dict(self.band_session.get(b, {}))
            S["bands"] = own
            if now - self.nbr_at > 600:
                self.nbr_at = now
                try:
                    S["channels"] = parsers.channel_advice(parsers.parse_neighbors(page(self.P["nbr"])), own)
                    S["channels_checked"] = NOW()
                except Exception:
                    pass
        # USB storage, once a minute; log plug-in and removal
        if F.get("usb") and now - self.usb_at > 60:
            self.usb_at = now
            try:
                usb = parsers.parse_usb(page(self.P["usb"]), page(self.P["dlna"]))
                usb["checked"] = NOW()
                after = dict((d["id"], d) for d in usb["drives"])
                before = dict((d["id"], d) for d in S["usb"]["drives"]) if S.get("usb") else None
                if before is not None:
                    for k, d in after.items():
                        if k not in before:
                            add_event("router", ("USB drive connected: %s %s" % (d["name"], d.get("size") or "")).strip(), "info", alert="usb")
                    for k, d in before.items():
                        if k not in after:
                            add_event("router", "USB drive removed: %s" % d["name"], "warn", alert="usb")
                S["usb"] = usb
            except Exception:
                pass

    def loop(self, stop, every=15):
        while not stop.is_set():
            t0 = time.time()
            try:
                self.step()
                self.S.pop("slow_error", None)
            except Exception as e:
                self.S["slow_error"] = str(e)[:160]
            stop.wait(max(1, every - (time.time() - t0)))
