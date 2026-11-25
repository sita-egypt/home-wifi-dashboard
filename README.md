# Home Wi-Fi Dashboard

A live dashboard for your home internet. It logs in to your router, reads the router's own admin pages, and shows what is
happening **right now**: your real internet speed, every device on the network, how healthy the connection is, and a log of
anything that went wrong. It runs on your PC only, and a setup wizard walks you through it in about two minutes.

## What you get

You choose which parts to switch on during setup (and can change it later):

| Feature | What it shows |
|---|---|
| **Live traffic and devices** *(always on)* | Download/upload speed refreshed every 2 seconds, and every connected device with Wi-Fi speed, signal bars, a name and an icon you can edit. |
| **Usage totals** | How much the whole home downloaded and uploaded this session, today and over 7 days. |
| **Connection quality** | Ping, packet loss and jitter; detects when the internet goes down. |
| **Activity log** | Internet drops, line reconnects, devices joining and leaving. |
| **Desktop alerts** | A Windows pop-up for an unknown device, an outage, or a router gauge going red. |
| **Router health gauges** | Fiber signal, router temperature, CPU and memory, each rated good / fair / poor. |
| **Internet connection details** | Public IP, time connected, DNS, active connections. |
| **Wi-Fi channels and bands** | How crowded your channels are, a suggested quieter one, traffic per 2.4 / 5 GHz band. |
| **USB storage** | The drive plugged into the router and which sharing services are on. |
| **Automatic speed tests** *(off by default)* | Your measured line speed over time. Uses about 65 MB per test. |

## What you need

* **Windows 10 or 11**
* **Python 3.8 or newer** (free, from [python.org](https://www.python.org/downloads/) or `winget install Python.Python.3.12`). Nothing else to install.
* **A Huawei HG8145-family fiber router.** Built and tested on the **EchoLife HG8145V5** (firmware V5R022C10S445). Other
  Huawei routers with the same admin pages may work. The setup wizard tests your router and tells you straight away what it
  can and cannot show, and switches off features your router doesn't support. Other brands are not supported.
* Your router's **admin password** (often on a sticker on the router) and to be connected to that router's network.

## Quick start

1. Unzip this folder anywhere.
2. Double-click **`Start Dashboard.cmd`**.
3. Your browser opens the **setup wizard**:
   1. *Welcome*: what it does and what stays on your PC.
   2. *Your router*: the address (found for you), username and password, then **Test connection**.
   3. *Features*: switch on what you want; anything your router can't provide is greyed out with the reason.
   4. *Finish*: choose to treat the devices connected now as yours, optionally put a shortcut on the desktop, and save.
4. The dashboard opens. Next time, double-click **`Start Dashboard.cmd`** (or the desktop shortcut). Close its window to stop it.

**Just want a look first?** Run `python server.py --demo`. It shows the dashboard with a *pretend* router and invented
devices, so you need no router or password. Nothing is saved.

## Your data and privacy

* **Your router password stays on this PC.** It is stored encrypted with Windows' own protection (DPAPI), which only your
  Windows account on this PC can decrypt, and is only ever sent to your router. It is not in `config.json` and not in the repo.
* **Only addresses on your own network are accepted** as the router address, so the password can't be sent to a server on the internet by mistake.
* **What leaves your PC:** *Connection quality* sends a tiny ping to Cloudflare (1.1.1.1) and Google (8.8.8.8) every 2 seconds.
  *Automatic speed tests* (if you turn them on) download and upload test data from Cloudflare. Nothing else is sent anywhere. There is no tracking and no account.
* **It only listens on this PC** (`127.0.0.1`), serves only the files in `web/`, and refuses requests that don't name this PC
  or that come from other web sites.
* **The router's certificate is remembered** the first time (routers use self-signed certificates). If it later changes, the
  dashboard stops and tells you, instead of trusting it blindly.
* Everything it learns lives in the `data/` folder: `config.json`, `secret.bin` (the encrypted password), `devices.json`
  (the names you chose), and the usage, event and speed-test history. **Never share `data/`.** It is excluded from git and
  from the zip made by `git archive`.

## Changing things later

* **Settings:** the link at the bottom of the dashboard re-opens the wizard (leave the password blank to keep it). Or run `python server.py --setup`.
* **Rename a device or change its icon:** hover over it in the table and click the pencil.
* **Different port:** run `python server.py --port 5200` (or set `"port"` in `data/config.json`).
* **Start over:** close the dashboard and delete the `data/` folder.

## Troubleshooting

| Problem | What to do |
|---|---|
| "Can't reach 192.168.x.x" | Check you are connected to that router (not a VPN or another network) and that the address opens in your browser. |
| "The router rejected the username or password" | Use the sticker's login. Wrong passwords can lock the router for a few minutes; the wizard only tries once. |
| The dashboard says it can't read the router, then recovers | The router allows **one admin login at a time**. If you open its admin page in a browser, the dashboard is signed out and signs back in within 30 seconds. |
| "The router's security certificate has changed" | If you replaced or reset the router, run setup again and use the "forget the old certificate" button. Otherwise treat it as suspicious. |
| "Could not start on port 5173" | Another program (or Windows) is using it. Run `python server.py --port 5200`. |
| "Python was not found" | Install Python 3.8+ and tick "Add python.exe to PATH". |
| Alerts don't pop up | Windows *Do not disturb* / *Focus* is hiding them. They still appear in the notification centre (Win + N). |
| Features are missing | Your router doesn't provide them (the wizard shows which and why), or you switched them off in Settings. |

## For developers

```
server.py       the local server, setup endpoints, and the pollers for each feature
routerclient.py router login, session and certificate pinning
parsers.py      pure functions that read the router's JavaScript-object pages
features.py     the feature list and the router capability check
config.py       settings and the encrypted password
extras.py       events, alerts, ping quality, device joins, slower router reads
mock_router.py  a pretend router (powers --demo and the tests; all data invented)
web/            dashboard.html, setup.html, icon   (the only files served)
tests/          python -m unittest discover -s tests -v
tools/make_icon.py   redraws the icon (needs Pillow)
```

Run the tests with `python -m unittest discover -s tests -v`. They use the pretend router and a temporary data folder, never a
real router.

The dashboard talks to the router by logging in like a browser and reading admin pages such as
`/html/bbsp/waninfo/waninfo.asp`; see `routerclient.PAGES` and `parsers.py`. Support for another router means a new
client and parsers that produce the same data (see `server.Runtime`), and a capability check in `features.detect`.

Notes: developed and tested on Python 3.14; the code sticks to features available since Python 3.8 but has not been run on older versions. Desktop alerts, the
desktop shortcut and password encryption are Windows-only (elsewhere the password is only obfuscated, with owner-only file permissions).
