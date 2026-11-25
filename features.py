"""The optional parts of the dashboard, and a check of which ones this router can actually provide."""
import os

import parsers

SPEEDTEST_CHOICES = [15, 30, 60, 120, 240]

# group: core (always on) | recommended | optional.  default: pre-ticked in the setup wizard.
FEATURES = [
    {"id": "live", "title": "Live traffic and devices", "group": "core", "required": True, "default": True,
     "desc": "Download and upload speed right now (refreshed every 2 seconds), and every connected device with its "
             "Wi-Fi speed, signal strength and a name you can edit."},
    {"id": "usage", "title": "Usage totals", "group": "recommended", "default": True,
     "desc": "How much the whole home downloaded and uploaded this session, today and over the last 7 days."},
    {"id": "quality", "title": "Connection quality", "group": "recommended", "default": True,
     "desc": "Ping, packet loss and jitter, and a warning when the internet goes down.",
     "note": "Sends a tiny ping to Cloudflare (1.1.1.1) and Google (8.8.8.8) every 2 seconds."},
    {"id": "log", "title": "Activity log", "group": "recommended", "default": True,
     "desc": "A timeline of internet drops, line reconnects, and devices joining or leaving."},
    {"id": "alerts", "title": "Desktop alerts", "group": "recommended", "default": True, "windows_only": True,
     "desc": "A Windows pop-up when an unknown device joins, the internet drops, or a router gauge turns red."},
    {"id": "health", "title": "Router health gauges", "group": "optional", "default": True,
     "desc": "Fiber signal strength, router temperature, CPU and memory, each rated good, fair or poor in plain words.",
     "needs": "A fiber (GPON) router that reports optical data."},
    {"id": "connection", "title": "Internet connection details", "group": "optional", "default": True,
     "desc": "Your public IP, how long the line has been connected, DNS servers and active connections."},
    {"id": "wifi", "title": "Wi-Fi channels and bands", "group": "optional", "default": True,
     "desc": "Scans neighbouring networks, rates how crowded your channels are, suggests a quieter one, and splits "
             "traffic between 2.4 and 5 GHz."},
    {"id": "usb", "title": "USB storage", "group": "optional", "default": True,
     "desc": "Shows the drive plugged into the router and which file-sharing services are switched on.",
     "needs": "A router with a USB port."},
    {"id": "speedtest", "title": "Automatic speed tests", "group": "optional", "default": False,
     "desc": "Measures your real line speed on a schedule, shows it as the speed capacity next to live traffic, and "
             "charts it over time.",
     "note": "Off by default: each test downloads about 50 MB and uploads 15 MB (65 MB in all). "
             "Every 30 minutes that is roughly 3 GB a day."},
]
BY_ID = {f["id"]: f for f in FEATURES}


def defaults():
    return {f["id"]: bool(f["default"]) for f in FEATURES}


def clean(selected):
    """Turn whatever the browser sent into a complete {feature: bool}; required features are always on."""
    out = defaults()
    if isinstance(selected, dict):
        for fid in out:
            if fid in selected:
                out[fid] = bool(selected[fid])
    for f in FEATURES:
        if f.get("required"):
            out[f["id"]] = True
    return out


def detect(client):
    """Read each page the features need and report which ones this router supports.
    Returns {"model", "firmware", "features": {id: {"ok": bool, "why": str}}}."""
    import routerclient  # imported here: routerclient -> config -> features would otherwise be a cycle

    def fetch(key):
        try:
            return client.page(routerclient.PAGES[key])
        except routerclient.RouterError as e:
            if e.kind in ("unreachable", "tls", "cert", "login", "not-huawei"):
                raise  # the connection itself is broken: that is not "feature missing"
            return ""
        except Exception:
            return ""  # a missing page is an answer, not a failure

    wan, devs = fetch("wan"), fetch("devices")
    info, optic = fetch("info"), fetch("optic")
    usbhost = fetch("usb")
    r = parsers.parse_info(info)
    ok, no = (lambda: {"ok": True, "why": ""}), (lambda why: {"ok": False, "why": why})
    live_ok = parsers.parse_wan_bytes(wan) is not None
    feats = {
        "live": ok() if live_ok else no("The router's traffic page isn't in the format this dashboard understands."),
        "usage": ok() if live_ok else no("Needs the internet traffic counters, which this router doesn't provide."),
        "quality": ok(), "log": ok(), "speedtest": ok(),
        "alerts": ok() if os.name == "nt" else no("Desktop alerts only work on Windows."),
        "health": ok() if parsers.parse_optic(optic).get("rx_dbm") is not None else no("This router doesn't report fiber or optical readings."),
        "connection": ok() if parsers.parse_conn(fetch("wan_cache"), fetch("v6_cache")).get("ip") else no("The router's connection page isn't available."),
        "wifi": ok() if parsers.parse_wlan(fetch("wlan")) else no("No Wi-Fi information found on this router."),
        "usb": ok() if parsers.has_usb_support(usbhost) else no("This router has no USB storage page."),
    }
    return {"model": r.get("model"), "firmware": r.get("firmware"), "devices": [d["mac"] for d in parsers.parse_devices(devs)],
            "features": feats}
