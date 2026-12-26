"""Draws the README images. Run it after changing an app's name, description, colours or icon:

    python docs/banner/render.py

Needs Edge or Chrome. The builds don't run this; an app without images gets a plain badge.
"""
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE.parent / "site"
SIZES = {"wide": (860, 132), "phone": (640, 330)}
BROWSERS = ["msedge", "chrome", "google-chrome", "chromium",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"]

CARD = """<!doctype html><meta charset="utf-8"><style>
@font-face { font-family: Figtree; src: url(%(font)s); font-weight: 300 900; }
* { box-sizing: border-box; margin: 0; }
body { width: 100vw; height: 100vh; overflow: hidden; font-family: Figtree; color: #fff; }
.card { position: relative; isolation: isolate; overflow: hidden; height: 100%%; border-radius: 26px; background: #0e1226; display: flex; align-items: center; gap: 22px; padding: 0 28px; }
.card::after { content: ""; position: absolute; inset: 0; border-radius: inherit; border: 1.5px solid rgb(255 255 255 / .18); }
.wave { position: absolute; z-index: -1; inset: 0; width: 100%%; height: 100%%; }
.tile { flex: none; display: grid; place-items: center; width: 76px; height: 76px; border-radius: 21px; box-shadow: inset 0 1px 0 rgb(255 255 255 / .45), 0 8px 16px -6px rgb(0 0 0 / .5);
  background: linear-gradient(160deg, rgb(255 255 255 / .22), transparent 50%%), %(tile)s; }
.tile svg { width: 41px; fill: #fff; }
.text { flex: 1; }
b { display: block; font-size: 29px; line-height: 1.1; font-weight: 800; letter-spacing: -.03em; }
p { margin-top: 6px; font-size: 16.5px; line-height: 1.35; color: #d5d9ea; max-width: 400px; text-wrap: balance; }
.add { flex: none; background: #fff; color: #10131f; border-radius: 16px; padding: 16px 24px; font-size: 18px; font-weight: 700; }
@media (max-width: 700px) {
  .card { flex-wrap: wrap; align-content: center; gap: 0 26px; padding: 0 34px; border-radius: 40px; }
  .tile { width: 112px; height: 112px; border-radius: 31px; }
  .tile svg { width: 60px; }
  b { font-size: 46px; }
  p { font-size: 27px; line-height: 1.25; margin-top: 8px; }
  .add { width: 100%%; margin-top: 30px; text-align: center; font-size: 33px; padding: 24px; border-radius: 26px; }
}
</style>
<div class="card">
<svg class="wave" viewBox="0 0 1440 860" preserveAspectRatio="none">
%(waves)s</svg>
%(icon)s<div class="text"><b>%(name)s</b><p>%(about)s</p></div><div class="add">%(button)s</div></div>"""

VISIT = """<!doctype html><meta charset="utf-8"><style>
@font-face { font-family: Figtree; src: url(%(font)s); font-weight: 300 900; }
body { margin: 0; }
div { height: 100vh; display: flex; align-items: center; justify-content: center; gap: .6em; border-radius: 26px; background: #2563eb;
  color: #fff; font: 800 30px Figtree; letter-spacing: -.02em; }
svg { width: 1em; fill: none; stroke: #fff; stroke-width: 3; stroke-linecap: round; stroke-linejoin: round; }
@media (max-width: 700px) { div { font-size: 44px; border-radius: 40px; } }
</style><div>Visit the download page<svg viewBox="0 0 24 24"><path d="M4 12h16M13 5l7 7-7 7"/></svg></div>"""

ADD = """<!doctype html><meta charset="utf-8"><style>
@font-face { font-family: Figtree; src: url(%(font)s); font-weight: 300 900; }
body { margin: 0; }
div { height: 100vh; display: flex; align-items: center; justify-content: center; box-sizing: border-box; border-radius: 16px; background: #0e1226; border: 1.5px solid rgb(255 255 255 / .28); color: #fff; font: 600 19px Figtree; }
@media (min-width: 500px) { div { font-size: 33px; border-radius: 26px; } }
</style><div>Add to Obtainium</div>"""

SHAPES = ["M430 860C700 600 860 700 1010 430S1300 60 1440 30V860Z", "M650 860C860 690 980 760 1110 540S1340 270 1440 240V860Z",
          "M900 860C1010 770 1130 800 1240 650S1390 480 1440 455V860Z"]


def waves(colors):
    return "".join(f'<path fill="{color}" d="{shape}"/>' for color, shape in zip(colors, SHAPES))


def tile(key):
    path = SITE / "icons" / f"{key}.svg"
    drawing = re.search(r"<path.*/>", path.read_text(encoding="utf-8"), re.S)[0] if path.exists() else ""
    return f'<div class="tile"><svg viewBox="0 0 24 24">{drawing}</svg></div>' if drawing else ""


def cards():
    apps = json.loads((HERE.parents[1] / "apps.json").read_text(encoding="utf-8"))["apps"]
    yield "obtainium", "Obtainium", "The free app that tells you when there's an update.", ["#33246f", "#6750a4", "#a78bea"], "#6750a4"
    yield "everything", "Get everything", "All the apps above in one tap, MicroG included.", ["#2f6bff", "#ff2e74", "#ffa63a"], "#000"
    yield "microg", "Morphe MicroG", "Install this first for YouTube and YouTube Music.", ["#12604f", "#1f8a70", "#46c79f"], "#1f8a70"
    for key, app in apps.items():
        a, b, *rest = app.get("colors", ["#4f8a8b", "#f2b872"])
        yield key, app["name"], app.get("about", ""), [f"color-mix(in srgb, {a} 60%, #0e1226)", a, b], rest[0] if rest else a


def main():
    browser = next((b for b in map(shutil.which, BROWSERS) if b), None)
    if not browser:
        sys.exit("Install Edge or Chrome first.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        def shoot(job):
            page, name, (width, height) = job
            subprocess.run([browser, "--headless", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
                            f"--user-data-dir={folder}/{name}", "--force-device-scale-factor=2", "--default-background-color=00000000",
                            "--virtual-time-budget=2000", f"--window-size={width},{height}",
                            f"--screenshot={HERE / name}.png", page.as_uri()], check=True, capture_output=True, timeout=60)

        jobs = [(HERE / "banner.html", "wide", (1280, 440)), (HERE / "banner.html", "phone", (640, 640))]
        visit = Path(folder) / "visit.html"
        visit.write_text(VISIT % {"font": (SITE / "fonts" / "figtree.woff2").as_uri()}, encoding="utf-8")
        jobs += [(visit, "visit-wide", (860, 92)), (visit, "visit-phone", (640, 150))]
        add = Path(folder) / "add.html"
        add.write_text(ADD % {"font": (SITE / "fonts" / "figtree.woff2").as_uri()}, encoding="utf-8")
        jobs += [(add, "add-wide", (230, 52)), (add, "add-phone", (640, 96))]
        for key, name, about, colors, color in cards():
            page = Path(folder) / f"{key}.html"
            page.write_text(CARD % {"font": (SITE / "fonts" / "figtree.woff2").as_uri(), "name": html.escape(name), "button": "Add to Obtainium" if key == "everything" else "Download APK", "about": html.escape(about),
                                    "waves": waves(colors), "tile": color, "icon": tile(key)}, encoding="utf-8")
            jobs += [(page, f"{key}-{size}", SIZES[size]) for size in SIZES]
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(shoot, jobs))
    print(f"Drew {len(jobs)} images")


if __name__ == "__main__":
    main()
