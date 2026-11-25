"""Talking to the router's admin pages: login, session handling and certificate pinning."""
import base64
import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
import urllib.parse

import config

# Admin pages the dashboard reads (Huawei HG8145 family).
PAGES = {
    "wan": "/html/bbsp/waninfo/waninfo.asp",
    "devices": "/html/bbsp/common/GetLanUserDevInfo.asp",
    "stations": "/html/amp/wlaninfo/getassociateddeviceinfo.asp",
    "info": "/html/ssmp/deviceinfo/deviceinfo.asp",
    "optic": "/html/amp/opticinfo/opticinfo.asp",
    "wan_cache": "/html/bbsp/common/wan_list_cache_wan.asp",
    "v6_cache": "/html/bbsp/common/wan_list_cache_wanipv6.asp",
    "wlan": "/html/amp/wlaninfo/wlaninfo.asp",
    "nbr": "/html/amp/wlaninfo/getneighbourAPinfo.asp",
    "usb": "/html/ssmp/usbftp/usbhost.asp",
    "dlna": "/html/ssmp/dlna/dlna.asp",
}


class RouterError(Exception):
    """kind: unreachable | tls | cert | login | not-huawei | wait | other"""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


def parse_url(raw):
    """'192.168.1.1', 'http://192.168.1.1:8080' ... -> (scheme, host, port). Bare addresses default to https."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("Enter your router's address, for example 192.168.1.1")
    if "://" not in raw:
        raw = "https://" + raw
    p = urllib.parse.urlparse(raw)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("That doesn't look like an address. Try something like 192.168.1.1")
    try:
        port = p.port
    except ValueError:
        raise ValueError("The port number in that address isn't valid")
    if port is None:
        port = 443 if p.scheme == "https" else 80
    elif not 1 <= port <= 65535:
        raise ValueError("The port number in that address isn't valid")
    return p.scheme, p.hostname, port


def is_local_host(host):
    """Router admin pages live on your own network. Refuse anything that points at the public internet,
    so a typo (or a trick) can never send your router password to somebody else's server."""
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            ips = [ipaddress.ip_address(a[4][0].split("%")[0]) for a in socket.getaddrinfo(host, None)]
        except OSError:
            return False
    return bool(ips) and all(ip.is_private or ip.is_loopback or ip.is_link_local for ip in ips)


class Router:
    def __init__(self, url, username, password):
        self.scheme, self.host, self.port = parse_url(url)
        self.user, self.pw = username or "", password or ""
        self.cookies = {}
        self.logged_in = False
        self.last_login_try = 0.0
        self.lock = threading.Lock()
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE  # routers use self-signed certificates; we pin them instead (_check_pin)

    @property
    def base(self):
        return "%s://%s:%s" % (self.scheme, self.host, self.port)

    # ---- certificate pinning (trust on first use) ----
    def _check_pin(self, fingerprint):
        path = config.DATA / "router.pin"
        key = "%s:%s" % (self.host, self.port)
        try:
            pins = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pins = {}
        if key not in pins:
            pins[key] = fingerprint
            config.write_json(path, pins)
        elif pins[key] != fingerprint:
            raise RouterError("cert", "The router's security certificate has changed since the first time this "
                                      "dashboard connected. If you replaced or reset the router, run setup again "
                                      "(Settings in the dashboard); otherwise someone may be intercepting your network.")

    def req(self, path, data=None, timeout=6):
        conn = None
        try:
            if self.scheme == "https":
                conn = http.client.HTTPSConnection(self.host, self.port, timeout=timeout, context=self.ctx)
                conn.connect()
                self._check_pin(hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest())
            else:
                conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
                conn.connect()
            headers = {"User-Agent": "Mozilla/5.0", "Referer": self.base + "/",
                       "Cookie": "; ".join("%s=%s" % kv for kv in self.cookies.items())}
            body = None
            if data is not None:
                body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            conn.request("POST" if data is not None else "GET", path, body=body, headers=headers)
            resp = conn.getresponse()
            for h in resp.headers.get_all("Set-Cookie") or []:
                k, _, v = h.split(";", 1)[0].partition("=")
                self.cookies[k.strip()] = v.strip()
            return resp.read().decode("utf-8", "replace"), resp.status
        except RouterError:
            raise
        except socket.timeout:
            raise RouterError("unreachable", "No answer from %s (timed out). Is the address right, and are you "
                                             "connected to this router's network?" % self.host)
        except ssl.SSLError as e:
            raise RouterError("tls", "Secure connection to %s failed (%s). Try http:// instead of https://." % (self.host, e))
        except OSError as e:
            raise RouterError("unreachable", "Can't reach %s:%s (%s)." % (self.host, self.port, getattr(e, "strerror", None) or e))
        finally:
            if conn is not None:
                conn.close()

    def login(self, force=False):
        if not self.pw:
            raise RouterError("login", "No router password has been saved yet.")
        if not force and time.time() - self.last_login_try < 30:  # routers lock you out after repeated failures
            raise RouterError("wait", "Login failed; trying again in 30 seconds.")
        self.last_login_try = time.time()
        self.cookies = {}
        token, status = self.req("/asp/GetRandCount.asp", data=b"")
        token = token.strip().lstrip("\ufeff")
        if status != 200 or not token or len(token) > 80 or "<" in token:
            raise RouterError("not-huawei", "This doesn't look like a Huawei HG8145-family router: it has no login "
                                            "token page. The dashboard can't talk to it.")
        self.cookies["Cookie"] = "body:Language:english:id=-1"
        self.req("/login.cgi", data={"UserName": self.user, "PassWord": base64.b64encode(self.pw.encode()).decode(),
                                     "Language": "english", "x.X_HW_Token": token})
        text, _ = self.req("/index.asp")
        self.logged_in = "txt_Password" not in text
        if not self.logged_in:
            raise RouterError("login", "The router rejected the username or password (it may also be locked for a "
                                       "few minutes after repeated wrong attempts).")
        self.last_login_try = 0.0

    def page(self, path):
        with self.lock:
            if not self.logged_in:
                self.login()
            text, status = self.req(path)
            if "txt_Password" in text or status in (302, 401, 403):
                self.logged_in = False  # session expired, or somebody else logged in to the router
                self.login()
                text, _ = self.req(path)
            return text
