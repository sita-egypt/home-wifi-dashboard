"""Parsers for the Huawei HG8145-family admin pages. Pure functions: text in, plain data out, no network.

The router builds its pages with JavaScript objects, e.g.
    new USERDevice("InternetGatewayDevice.LANDevice.1.X_HW_UserDev.1","192\\x2e168\\x2e1\\x2e20",...)
js_objects() pulls those constructor arguments out as a list of strings.
"""
import re

IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def unescape_js(s):
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s)


def js_objects(text, ctor):
    """The string arguments of every `new <ctor>(...)` in a router page."""
    out = []
    for m in re.finditer(r"new\s+%s\s*\((.*?)\)\s*(?:[,)]|$)" % re.escape(ctor), text or "", re.S):
        out.append([unescape_js(a) for a in re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))])
    return out


def num(s):
    try:
        return float(str(s).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


# ---------- devices ----------
def parse_devices(text):
    """USERDevice(domain, ip, mac, port, ipType, os, status, portType, onlineTime, hostName, ...)"""
    devs, seen = [], set()
    for a in js_objects(text, "USERDevice"):
        if len(a) < 10 or not MAC_RE.match(a[2]):
            continue
        mac = a[2].lower()
        if mac in seen:  # the router lists every device twice
            continue
        seen.add(mac)
        devs.append({"ip": a[1], "mac": mac, "name": a[9], "status": a[6], "port": a[3],
                     "os": a[5], "online_for": a[8]})
    return devs


def parse_stations(text):
    """Wi-Fi link per device. stAssociatedDevice(domain, mac, uptime, RxRate, TxRate, RSSI, ...).
    RxRate = router receiving = the device's upload; TxRate = its download (Mbps link rate)."""
    out = {}
    for a in js_objects(text, "stAssociatedDevice"):
        if len(a) >= 6 and MAC_RE.match(a[1]):
            try:
                out[a[1].lower()] = {"link_down": int(a[4]), "link_up": int(a[3]), "rssi": int(a[5])}
            except ValueError:
                pass
    return out


# ---------- internet traffic ----------
def parse_wan_bytes(text):
    """(rx_bytes, tx_bytes) of the internet line = the WANStats entry with the most traffic.
    WANStats(domain, txPackets, txBytes, txErrors, txDiscarded, rxPackets, rxBytes, rxErrors, rxDiscarded)"""
    best = None
    for a in js_objects(text, "WANStats"):
        if len(a) >= 9 and a[2].isdigit() and a[6].isdigit():
            rx, tx = int(a[6]), int(a[2])
            if best is None or rx + tx > best[0] + best[1]:
                best = (rx, tx)
    return best


# ---------- router health ----------
def parse_info(devinfo):
    """CPU, memory, NAT sessions, model and firmware from deviceinfo.asp (the serial number is deliberately ignored)."""
    r = {}
    for key, var in (("cpu", "cpuUsed"), ("mem", "memUsed")):
        m = re.search(r"var\s+%s\s*=\s*'([^']*)'" % var, devinfo or "")
        r[key] = num(m.group(1)) if m else None
    m = re.search(r"var\s+NatSessionInfo\s*=\s*'(\d+)\s*/\s*(\d+)'", devinfo or "")
    if m:
        r["nat"], r["nat_max"] = int(m.group(1)), int(m.group(2))
    d = js_objects(devinfo, "stDeviceInfo")  # (domain, serial, hardware, software, model, ...)
    if d and len(d[0]) > 4:
        r["model"], r["firmware"] = d[0][4], d[0][3]
    return r


def parse_optic(optic):
    """Fiber light levels and module temperature from opticinfo.asp (GPON routers only)."""
    r = {}
    o = js_objects(optic, "stOpticInfo")  # (domain, status, TxPower, RxPower, voltage mV, temperature C, bias mA, ...)
    if o and len(o[0]) >= 7:
        r.update(tx_dbm=num(o[0][2]), rx_dbm=num(o[0][3]), voltage=num(o[0][4]), temp=num(o[0][5]), bias=num(o[0][6]))
    m = re.search(r"var\s+opticTxRxRef\s*=\s*'([^']*)'", optic or "")
    if m:  # e.g. "0.5 to 5.0dBm:-27.0 to -8.0dBm"
        rng = [re.findall(r"-?\d+(?:\.\d+)?", part) for part in m.group(1).split(":")]
        if len(rng) == 2 and len(rng[0]) == 2 and len(rng[1]) == 2:
            r.update(tx_ref=[float(x) for x in rng[0]], rx_ref=[float(x) for x in rng[1]])
    return r


def parse_router_stats(devinfo, optic):
    r = parse_info(devinfo)
    r.update(parse_optic(optic))
    return r


# ---------- internet connection ----------
def parse_conn(wan_cache, v6_cache):
    """Details of the first PPP internet connection (field order from the router's WanPPP object)."""
    ppp = js_objects(wan_cache, "WanPPP")
    c = {}
    if ppp and len(ppp[0]) > 40:
        a = ppp[0]
        c = {"status": a[12] or a[5], "error": a[6], "ip": a[14], "gateway": a[15],
             "dns": [x for x in a[18].split(",") if x], "uptime": int(a[40]) if a[40].isdigit() else None,
             "exchange": a[38], "name": a[8]}
    v6 = js_objects(v6_cache, "IPv6WanInfo")
    if v6 and len(v6[0]) > 2:
        c["ipv6"] = v6[0][2]
    return c


# ---------- Wi-Fi ----------
def parse_wlan(text):
    """Own Wi-Fi channels and per-band byte counters from wlaninfo.asp. Keys: '2.4' and '5'."""
    bands = {}
    for a in js_objects(text, "stWlan"):  # (domain, enable, name, ssid, ..., Channel[13], ..., standard[15], ..., auto[23])
        if len(a) > 13:
            band = "5" if ".WLANConfiguration.5" in a[0] or (len(a) > 15 and a[15].startswith("11a")) else "2.4"
            bands.setdefault(band, {}).update(ssid=a[3], channel=int(a[13]) if a[13].isdigit() else None,
                                              auto=(a[23] == "1") if len(a) > 23 else None)
    for a in js_objects(text, "stPacketInfo"):  # (domain, bytesSent, pktsSent, bytesRecv, pktsRecv)
        if len(a) >= 5 and a[1].isdigit() and a[3].isdigit():
            band = "5" if a[0].endswith(".5") else "2.4"
            bands.setdefault(band, {}).update(sent=int(a[1]), recv=int(a[3]))
    return bands


def parse_neighbors(text):
    out = []
    for a in js_objects(text, "stNeighbourAP"):  # (domain, SSID, BSSID, type, Channel, RSSI, Noise, ...)
        if len(a) >= 6 and a[4].isdigit():
            out.append({"ssid": a[1].strip() or "(hidden)", "bssid": a[2].lower(), "channel": int(a[4]),
                        "rssi": int(a[5]) if a[5].lstrip("-").isdigit() else None,
                        "band": "5" if ".Radio.2." in a[0] or int(a[4]) > 14 else "2.4"})
    return out


def channel_advice(nbrs, own):
    """Crowding per channel and the quietest choice. Each neighbour counts by signal strength (closer = louder)."""
    weight = lambda r: 10 ** ((r if r is not None else -90) / 10) * 1e9
    res = {}
    for band, cands in (("2.4", [1, 6, 11]), ("5", [36, 40, 44, 48, 149, 153, 157, 161])):
        aps = [n for n in nbrs if n["band"] == band]

        def score(ch):
            if band == "2.4":  # 2.4 GHz channels overlap up to 4 apart
                return sum(weight(n["rssi"]) * max(0, (5 - abs(n["channel"] - ch)) / 5) for n in aps)
            block = lambda c: (c - 36) // 16 if c < 100 else 10 + (c - 149) // 16  # 80 MHz blocks
            return sum(weight(n["rssi"]) * (1 if n["channel"] == ch else .5 if block(n["channel"]) == block(ch) else 0) for n in aps)

        scores = {ch: score(ch) for ch in cands}
        cur = (own.get(band) or {}).get("channel")
        best = min(scores, key=scores.get)
        cur_score = score(cur) if cur else None
        better = cur is not None and best != cur and scores[best] < 0.5 * (cur_score or 0)
        res[band] = {"current": cur, "auto": (own.get(band) or {}).get("auto"), "best": best, "suggest": better,
                     "count": len(aps), "same": sum(1 for n in aps if n["channel"] == cur),
                     "per_channel": {str(ch): sum(1 for n in aps if n["channel"] == ch) for ch in sorted({n["channel"] for n in aps})},
                     "neighbors": sorted(aps, key=lambda n: -(n["rssi"] if n["rssi"] is not None else -100))[:12]}
    return res


# ---------- USB ----------
def parse_usb(usbhost, dlna):
    """USB storage attached to the router, and the services that can share it."""
    drives = []
    for a in js_objects(usbhost, "stUsbInfo"):  # (mount path, device name like "Vendor_16GB_VFAT")
        if len(a) >= 2 and a[0].startswith("/mnt/"):
            raw = a[1]
            parts = raw.split("_")
            fs = {"VFAT": "FAT32", "NTFS": "NTFS", "EXFAT": "exFAT", "EXT4": "ext4", "EXT3": "ext3", "EXT2": "ext2"}.get(parts[-1].upper(), parts[-1]) if len(parts) > 1 else "-"
            m = re.search(r"(\d+(?:\.\d+)?)\s*([GT]B)", raw, re.I)
            name = " ".join(p for p in parts[:-1] if not re.fullmatch(r"\d+(?:\.\d+)?[GT]B", p, re.I)) or raw
            drives.append({"mount": a[0], "id": a[0].rsplit("/", 1)[-1], "name": name, "fs": fs,
                           "size": "%s %s" % (m.group(1), m.group(2).upper()) if m else None})
    svc = {}
    f = js_objects(usbhost, "stFtpSrvCfg")  # (domain, enable, username, port, rootdir, users)
    if f and len(f[0]) >= 4:
        svc["ftp"] = {"on": f[0][1] == "1", "port": f[0][3]}
    sf = js_objects(usbhost, "stSFTPSrvCfg")  # (domain, enable, port, lanEnable, wanEnable, status, ...)
    if sf and len(sf[0]) >= 5:
        svc["sftp"] = {"on": sf[0][1] == "1", "port": sf[0][2], "wan": sf[0][4] == "1"}
    d = js_objects(dlna, "stDlnaService")  # (domain, enable, shareAllPath)
    if d and len(d[0]) >= 2:
        svc["dlna"] = {"on": d[0][1] == "1"}
    return {"drives": drives, "services": svc}


def has_usb_support(usbhost):
    """True when the router has a USB page at all (a drive does not have to be plugged in)."""
    return bool(usbhost) and ("stUsbInfo" in usbhost or "stUSBDevice" in usbhost)
