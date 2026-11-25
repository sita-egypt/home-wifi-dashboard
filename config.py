"""Settings and the saved router password.

Everything the dashboard learns about your network lives in the data/ folder next to this file:
  config.json   router address, user name, chosen features (no password)
  secret.bin    the router password, encrypted with Windows DPAPI: only your Windows account on this PC can read it
  router.pin    fingerprint of the router's security certificate
  devices.json  names you gave your devices      usage.json / events.json / seen.json / history.json   history
Nothing in data/ is ever served to the browser, and it is excluded from git.
"""
import base64
import json
import os
from pathlib import Path

import features

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("WIFIDASH_DATA") or (ROOT / "data"))
IS_WINDOWS = os.name == "nt"
DEFAULT_PORT = 5173
CONFIG_VERSION = 1


# ---------- small file helpers ----------
def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


# ---------- password storage ----------
_ENTROPY = b"home-wifi-dashboard/v1"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32, _kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    _P = ctypes.POINTER(_BLOB)
    _crypt32.CryptProtectData.argtypes = [_P, wintypes.LPCWSTR, _P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, _P]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [_P, ctypes.c_void_p, _P, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, _P]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data):
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(protect, data):
        src, keep1 = _blob(data)
        ent, keep2 = _blob(_ENTROPY)
        out = _BLOB()
        fn = _crypt32.CryptProtectData if protect else _crypt32.CryptUnprotectData
        args = (ctypes.byref(src), "home-wifi-dashboard", ctypes.byref(ent), None, None, 0, ctypes.byref(out)) if protect \
            else (ctypes.byref(src), None, ctypes.byref(ent), None, None, 0, ctypes.byref(out))
        if not fn(*args):
            raise OSError("Windows could not %s the saved password" % ("encrypt" if protect else "decrypt"))
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def encrypt_secret(text):
    raw = text.encode("utf-8")
    return _dpapi(True, raw) if IS_WINDOWS else base64.b64encode(raw)


def decrypt_secret(blob):
    raw = _dpapi(False, blob) if IS_WINDOWS else base64.b64decode(blob)
    return raw.decode("utf-8")


def _secret_path():
    return DATA / ("secret.bin" if IS_WINDOWS else "secret.txt")


def set_password(password):
    DATA.mkdir(parents=True, exist_ok=True)
    p = _secret_path()
    p.write_bytes(encrypt_secret(password))
    if not IS_WINDOWS:
        os.chmod(p, 0o600)  # readable by you only (note: not encrypted off Windows)


def get_password():
    try:
        return decrypt_secret(_secret_path().read_bytes())
    except Exception:
        return ""


def has_password():
    return _secret_path().exists()


# ---------- settings ----------
def defaults():
    return {"version": CONFIG_VERSION, "router_url": "", "username": "admin", "features": features.defaults(),
            "speedtest_minutes": 30, "poll_seconds": 2, "port": DEFAULT_PORT}


def load():
    cfg = defaults()
    saved = read_json(DATA / "config.json", {})
    if isinstance(saved, dict):
        feats = saved.pop("features", None)
        cfg.update(saved)
        cfg["features"] = features.clean(feats if feats is not None else cfg["features"])
    cfg["port"] = _int(cfg.get("port"), DEFAULT_PORT, 1024, 65535)
    cfg["poll_seconds"] = max(1, min(30, _int(cfg.get("poll_seconds"), 2, 1, 30)))
    cfg["speedtest_minutes"] = _int(cfg.get("speedtest_minutes"), 30, 5, 1440)
    return cfg


def _int(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def save(cfg):
    out = dict(cfg)
    out.pop("password", None)  # the password never goes into config.json
    write_json(DATA / "config.json", out)


def is_configured():
    cfg = load()
    return (DATA / "config.json").exists() and bool(cfg.get("router_url")) and has_password()
