# Home Wi-Fi Dashboard

A live dashboard for your home internet that runs on your own PC. It signs in to your router the way a browser does, reads
the router's own admin pages every 2 seconds, and shows what is happening **right now**: your real internet speed, every
device on the network, how healthy the line is, and a log of anything that went wrong.

A setup wizard does the configuration in about two minutes. Nothing to install apart from Python, no account, no cloud.

![The dashboard running against the built-in demo router (all names and addresses are invented)](docs/screenshot.png)

<sub>Screenshot from demo mode: every device, name and address in it is invented.</sub>

**Contents:** [Features](#features) · [Requirements](#requirements) · [Install and first run](#install-and-first-run) ·
[Try it without a router](#try-it-without-a-router) · [Privacy and security](#privacy-and-security) ·
[Everyday use](#everyday-use) · [Troubleshooting](#troubleshooting) · [For developers](#for-developers)

## Features

You pick which parts to switch on in the setup wizard, and can change it any time from **Settings**. Anything your router
can't provide is greyed out in the wizard, with the reason.

| Feature | What it shows | Default |
|---|---|---|
| **Live traffic and devices** | Download and upload speed refreshed every 2 seconds with a 5-minute chart, and every connected device with its Wi-Fi link speed, signal bars, band, and a name and icon you can edit. The table sorts by any column. | Always on |
| **Usage totals** | How much the whole home downloaded and uploaded this session, today, and over the last 7 days. | On |
| **Connection quality** | Ping to the internet and to the router, packet loss and jitter. Detects when the internet goes down. | On |
| **Activity log** | Internet drops (with how long), line reconnects (with the new public IP), devices joining and leaving, router warnings. | On |
| **Desktop alerts** | A Windows notification when an unknown device joins, the internet drops, or a router gauge turns red. | On (Windows only) |
| **Router health gauges** | Fiber signal, router temperature, CPU and memory, each rated *good*, *fair* or *poor* in plain words. | On |
| **Internet connection details** | Public IP, how long the line has been up, gateway, DNS servers, active connections. | On |
| **Wi-Fi channels and bands** | Scans neighbouring networks, rates how crowded your channels are, suggests a quieter one, and splits traffic between 2.4 and 5 GHz. | On |
| **USB storage** | The drive plugged into the router (size, format) and which sharing services (FTP, SFTP, media server) are on. | On |
| **Automatic speed tests** | Measures your real line speed on a schedule (every 15 minutes to 4 hours) and shows it as the capacity next to live traffic. | **Off**: each test uses about 65 MB, roughly 3 GB a day at every 30 minutes |

**What it can't show:** how much each individual device has *downloaded*. These routers don't count traffic per device in
the download direction, so the dashboard shows each device's Wi-Fi link speed instead, and usage totals for the whole home.

## Requirements

* **Windows 10 or 11.** It also runs on macOS and Linux, but desktop alerts, the desktop shortcut and password encryption are Windows-only.
* **Python 3.8 or newer.** Get it free from [python.org](https://www.python.org/downloads/) (tick **Add python.exe to PATH** on the
  first screen) or run `winget install Python.Python.3.12`. No other packages are needed.
* **A Huawei HG8145-family fiber router.** Built and tested on the **EchoLife HG8145V5** (firmware V5R022C10S445). Other Huawei
  routers with the same admin pages may work; the wizard tests yours and tells you straight away. Other brands are not supported.
* Your router's **admin username and password** (often on a sticker on the router), and this PC connected to that router's network.

## Install and first run

1. **Get the files.** On this repository's GitHub page click **Code → Download ZIP** and unzip it anywhere, or clone it:
   ```powershell
   git clone https://github.com/sita-egypt/home-wifi-dashboard.git
   ```
2. **Double-click `Start Dashboard.cmd`.** It checks for Python and starts the dashboard.
3. **Your browser opens the setup wizard:**
   1. **Welcome:** what the dashboard does and what stays on your PC.
   2. **Your router:** the address is filled in for you. Enter the username and password and click **Test connection**.
   3. **Features:** tick what you want. Features your router doesn't support are greyed out.
   4. **Finish:** choose whether the devices connected right now count as *yours* (so only newcomers are flagged), optionally
      add a desktop shortcut, and save.
4. **The dashboard opens** at <http://127.0.0.1:5173/>. Next time, double-click `Start Dashboard.cmd` or the desktop shortcut.
   If it's already running, it just opens the page. Close its window to stop it.

## Try it without a router

```powershell
python server.py --demo
```

Opens the full dashboard against a *pretend* router with invented devices. You need no router or password, and nothing is saved.

## Privacy and security

* **The password stays on this PC.** It's stored encrypted with Windows' own data protection (DPAPI), which only your Windows
  account on this PC can unlock, and it's only ever sent to your router. It is not in `config.json` and never in git.
* **Only local addresses are accepted** as the router address, so the password can't be sent to a server on the internet by mistake.
* **The router's certificate is remembered** on first connection (routers use self-signed certificates). If it later
  changes, the dashboard stops and tells you instead of trusting it blindly.
* **It only listens on this PC** (`127.0.0.1`), serves only the files in `web/`, and refuses requests from other web sites.
* **What leaves your PC:** *Connection quality* sends a small ping to Cloudflare (1.1.1.1) and Google (8.8.8.8) every 2 seconds.
  *Automatic speed tests*, if you turn them on, download and upload test data from Cloudflare. Nothing else goes anywhere: no
  tracking, no analytics, no account.
* **Everything it learns lives in `data/`:** `config.json`, `secret.bin` (the encrypted password), `devices.json` (the names you
  chose), and the usage, event and speed-test history. `data/` is excluded from git. **Never share or commit it.**

## Everyday use

| To… | Do this |
|---|---|
| Rename a device or change its icon | Hover over its row and click the ✎ pencil. |
| Sort the device table | Click any column header; click again to reverse. Your choice is remembered. |
| Change features, password or router | Click **Settings** at the bottom of the dashboard (leave the password blank to keep it), or run `python server.py --setup`. |
| Use a different port | `python server.py --port 5200`, or set `"port"` in `data/config.json`. |
| Start without opening a browser | `python server.py --no-browser` |
| Start over | Close the dashboard and delete the `data/` folder. |

## Troubleshooting

| Problem | What to do |
|---|---|
| "Can't reach 192.168.x.x" | Check this PC is on that router's network (not a VPN or another Wi-Fi) and that the address opens in your browser. |
| "The router rejected the username or password" | Use the login from the router's sticker. Wrong passwords can lock the router for a few minutes, so the wizard only tries once. |
| The dashboard briefly can't read the router, then recovers | The router allows **one admin login at a time**. Opening its admin page in a browser signs the dashboard out; it signs back in within 30 seconds. |
| "The router's security certificate has changed" | If you replaced or reset the router, run setup again and use **forget the old certificate**. Otherwise treat it as suspicious. |
| "Could not start on port 5173" | Another program is using that port. Run `python server.py --port 5200`. |
| "Python was not found" | Install Python 3.8+ and tick **Add python.exe to PATH**, then try again. |
| Alerts don't pop up | Windows *Do not disturb* or *Focus* is hiding them. They still collect in the notification centre (Win + N). |
| A feature is missing | Your router doesn't provide it (the wizard says why), or it's switched off in **Settings**. |

## For developers

```
server.py          local web server, setup endpoints, and the pollers for each feature
routerclient.py    router login, session handling and certificate pinning
parsers.py         pure functions that read the router's JavaScript-object pages
features.py        the feature list and the router capability check
config.py          settings and the encrypted password
extras.py          events, alerts, ping quality, device joins, slower router reads
mock_router.py     a pretend router (powers --demo and the tests; all data invented)
web/               dashboard.html, setup.html, icon (the only files served)
tests/             unit and end-to-end tests
tools/make_icon.py redraws the icon (needs Pillow)
docs/              README screenshot
```

Run the tests (they use the pretend router and a temporary data folder, never a real router):

```powershell
python -m unittest discover -s tests -v
```

The dashboard reads admin pages such as `/html/bbsp/waninfo/waninfo.asp`; see `routerclient.PAGES` and `parsers.py`. To
support another router, write a client and parsers that produce the same data (see `server.Runtime`) and add a capability
check in `features.detect`.

Developed and tested on Python 3.14. The code sticks to features available since Python 3.8 but hasn't been run on older
versions. Off Windows, the password is only obfuscated and protected with owner-only file permissions.
