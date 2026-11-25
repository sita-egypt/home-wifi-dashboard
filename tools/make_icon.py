"""Draws assets/wifi-dashboard.ico and web/icon.png: glowing rings in the dashboard colours around a Wi-Fi symbol."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

S = 1024  # draw large, scale down for smooth edges
BG, CARD = (11, 11, 13, 255), (24, 24, 28, 255)
RINGS = [  # (colour, radius, start deg, sweep deg) - clockwise from 12 o'clock, like the gauges
    ((166, 139, 250), 430, -90, 300),  # purple  devices
    ((123, 150, 255), 352, -90, 250),  # blue    download
    ((143, 214, 90), 274, -90, 200),   # green   upload
    ((240, 138, 75), 196, -90, 150),   # orange  ping
]
W = 46  # ring stroke


def arc_layer(color, r, start, sweep, width, alpha=255):
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    c = S / 2
    box = (c - r, c - r, c + r, c + r)
    d.arc(box, start, start + sweep, fill=color + (alpha,), width=width)
    # round caps
    import math
    for ang in (start, start + sweep):
        a = math.radians(ang)
        x, y = c + (r - width / 2) * math.cos(a), c + (r - width / 2) * math.sin(a)
        d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=color + (alpha,))
    return layer


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# rounded dark tile
tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(tile).rounded_rectangle((16, 16, S - 16, S - 16), radius=210, fill=BG)
ImageDraw.Draw(tile).rounded_rectangle((16, 16, S - 16, S - 16), radius=210, outline=(255, 255, 255, 28), width=6)
img.alpha_composite(tile)

for color, r, start, sweep in RINGS:
    img.alpha_composite(arc_layer((255, 255, 255), r, -90, 360, W, alpha=16))       # faint track
    glow = arc_layer(color, r, start, sweep, W + 26, alpha=150).filter(ImageFilter.GaussianBlur(34))
    img.alpha_composite(glow)                                                        # shine
    img.alpha_composite(arc_layer(color, r, start, sweep, W))                        # ring

# Wi-Fi symbol in the centre
c = S / 2
sym = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(sym)
white = (243, 243, 245, 255)
for rr in (118, 72):
    d.arc((c - rr, c - rr + 40, c + rr, c + rr + 40), 225, 315, fill=white, width=26)
d.ellipse((c - 20, c + 20, c + 20, c + 60), fill=white)
img.alpha_composite(sym.filter(ImageFilter.GaussianBlur(10)).point(lambda v: v // 3) if False else sym)

ROOT = Path(__file__).resolve().parent.parent
out = ROOT / "assets" / "wifi-dashboard.ico"
small = img.resize((256, 256), Image.LANCZOS)
small.save(out, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
small.save(ROOT / "web" / "icon.png")
print("wrote", out)
