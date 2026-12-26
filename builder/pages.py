"""Generates everything users click: README app list, Obtainium imports and the download page."""
import html
import json
import re
import shutil
from datetime import date
from urllib.parse import quote

from .common import ROOT, gh_json, log
from .releases import all_releases, by_app, update_history

START, END = "<!-- apps:start -->", "<!-- apps:end -->"
REDIRECT = "https://apps.obtainium.imranr.dev/redirect?r="
# Straight to files that work on every phone: a release page with dozens of files is confusing. This one is always the newest.
OBTAINIUM = "https://github.com/ImranR98/Obtainium/releases/latest/download/app-release.apk"
MICROG_PAGE = "https://github.com/MorpheApp/MicroG-RE/releases/latest"


def obtainium_app(config, app):
    settings = {
        "includePrereleases": False,
        "fallbackToOlderReleases": True,
        # Titles look like "YouTube 21.35.448 (patches 2.8.0)"; the digit keeps YouTube and YouTube Music apart.
        "filterReleaseTitlesByRegEx": f"^{app['name']} [0-9]",
        "apkFilterRegEx": f"^{app['key']}-(arm64-v8a|armeabi-v7a|x86_64|x86)\\.apk$",
        "autoApkFilterByArch": True,
        # The tag is the version: it also changes when only the patches are updated.
        "versionDetection": False,
        "appName": f"{app['name']} ({app['patches_name']})",
    }
    return {
        "id": app["installed_package"],
        "url": f"https://github.com/{config['repo']}",
        "author": config["repo"].split("/")[0],
        "name": settings["appName"],
        "preferredApkIndex": 0,
        "additionalSettings": json.dumps(settings, separators=(",", ":")),
        "overrideSource": "GitHub",
    }


def microg_app():
    """MicroG straight from its own makers. We only link to it, we don't build it."""
    settings = {
        "includePrereleases": False,
        "apkFilterRegEx": r"^microg-[0-9.]+-icon-(arm64-v8a|armeabi-v7a)\.apk$",
        "autoApkFilterByArch": True,
        "versionDetection": True,
        "appName": "Morphe MicroG",
    }
    return {
        "id": "app.morphe.android.gms",
        "url": "https://github.com/MorpheApp/MicroG-RE",
        "author": "MorpheApp",
        "name": settings["appName"],
        "preferredApkIndex": 0,
        "additionalSettings": json.dumps(settings, separators=(",", ":")),
        "overrideSource": "GitHub",
    }


def microg_download():
    """MicroG's file for every phone. Its name has the version in it, so there's no permanent link."""
    try:
        for asset in gh_json("repos/MorpheApp/MicroG-RE/releases/latest")["assets"]:
            if re.fullmatch(r"microg-[0-9.]+\.apk", asset["name"]):
                return asset["browser_download_url"]
    except Exception as error:  # the release page still works
        log(f"Could not look up MicroG's download: {error}")
    return MICROG_PAGE


def everything(config):
    """All our apps, with MicroG first when one of them needs it."""
    apps = list(config["apps"].values())
    needed = [microg_app()] if any(a.get("needs_microg") for a in apps) else []
    return needed + [obtainium_app(config, a) for a in apps]


def deep_link(kind, data):
    return f"{REDIRECT}obtainium://{kind}/{quote(json.dumps(data, separators=(',', ':')), safe='')}"


def latest(config, releases):
    """Newest release per app, with a download link per ABI."""
    grouped = by_app(config, releases)
    result = {}
    for key, entries in grouped.items():
        if not entries:
            continue
        (_, version, patches, _), release = entries[0]
        result[key] = {
            "version": version, "patches": patches, "page": release["html_url"], "date": release["published_at"][:10],
            "files": {a["name"].removeprefix(key + "-").removesuffix(".apk"): (a["browser_download_url"], a["size"])
                      for a in release["assets"] if a["name"].endswith(".apk")},
        }
    return result


def button(config, key, link, label):
    """The app's card as one big button, or a plain badge if docs/banner/render.py hasn't drawn it yet.

    READMEs can't use CSS, but GitHub keeps <source> with its media rule, so phones get their own image.
    """
    label = html.escape(label)
    if (ROOT / "docs" / "banner" / f"{key}-wide.png").exists():
        base = f"https://raw.githubusercontent.com/{config['repo']}/main/docs/banner/{key}"
        image = (f'<picture><source media="(max-width: 767px)" srcset="{base}-phone.png">'
                 f'<img src="{base}-wide.png" alt="{label}"></picture>')
    else:
        image = f'<img src="https://img.shields.io/badge/Add_to-Obtainium-6750A4?style=for-the-badge" alt="{label}">'
    return f'<a href="{html.escape(link)}">{image}</a>'


def add_button(config, link, name):
    """The smaller, optional button under a card."""
    base = f"https://raw.githubusercontent.com/{config['repo']}/main/docs/banner/add"
    return (f'<a href="{html.escape(link)}"><picture><source media="(max-width: 767px)" srcset="{base}-phone.png" width="640">'
            f'<img src="{base}-wide.png" width="230" alt="Add {html.escape(name)} to Obtainium"></picture></a>')


def by_phone(files):
    """(processor, (url, size)) pairs, the file for most phones first."""
    names = list(ABI_NAMES)
    return sorted(files.items(), key=lambda f: names.index(f[0]) if f[0] in names else len(names))


def readme_apps(config, current, microg=MICROG_PAGE):
    """One card per app, not a table: GitHub shrinks buttons in table columns on phones.

    The card downloads the APK. Obtainium is a recommendation, never a requirement.
    """
    apps = config["apps"]
    parts = []
    needs = [a["name"] for a in apps.values() if a.get("needs_microg")]
    if needs:
        parts += ['<a name="morphe-microg"></a>',
                  button(config, "microg", microg, "Download Morphe MicroG"),
                  add_button(config, deep_link("app", microg_app()), "Morphe MicroG"),
                  f"**{' and '.join(needs)} won't open without it.** Older MicroG apps, such as ReVanced's or Vanced's, "
                  "won't work, even if you already have one. The other apps don't need it. "
                  "Made by [Morphe](https://github.com/MorpheApp/MicroG-RE)."]
    for key, app in apps.items():
        now = current.get(key)
        source = f"[{app['patches_name']}](https://github.com/{app['patches']})"
        add = add_button(config, deep_link("app", obtainium_app(config, app)), app["name"])
        if now:
            (_, (url, _)), *others = by_phone(now["files"])
            older = "".join(f"<br>[Download for {ABI_NAMES.get(abi, abi).lower()}]({link})" for abi, (link, _) in others)
            clash = f"**Uninstall the official {app['name']} app first.**<br>" if app["installed_package"] == app.get("package") else ""
            parts += [button(config, key, url, f"Download {app['name']}"), add,
                      f"{clash}Version [{now['version']}]({now['page']}) · {now['date']} · {source} patches {now['patches']}{older}"]
        else:
            parts += [button(config, key, f"https://github.com/{config['repo']}/releases", app["name"]), add,
                      f"**{app['name']}** · First build pending · {source} patches"]
    parts += ["## Automatic updates (optional)",
              "You don't need Obtainium, but we recommend it. The Play Store can't update patched apps, so without it "
              "you'd have to come back here for each new version. Obtainium is a free, open-source app that:",
              "- tells you when there's an update\n- picks the right file for your phone\n- downloads straight from this repository",
              "Install it, then tap **Add to Obtainium** on the apps you want, or add them all at once.",
              button(config, "obtainium", OBTAINIUM, "Download Obtainium"),
              button(config, "everything", deep_link("apps", everything(config)), "Add everything to Obtainium")]
    return "\n\n".join(parts)


ABI_NAMES = {"arm64-v8a": "Most phones", "armeabi-v7a": "Older 32-bit phones", "x86_64": "Emulators", "x86": "Old emulators"}


def icon(key):
    path = ROOT / "docs" / "site" / "icons" / f"{key}.svg"
    if not path.exists():
        return ""
    drawing = re.search(r"<path.*/>", path.read_text(encoding="utf-8"), re.S)
    return f'<svg viewBox="0 0 24 24" aria-hidden="true">{drawing[0]}</svg>' if drawing else ""


def paint(app):
    """The app's two glow colours and its icon colour, as CSS variables."""
    colors = app.get("colors", ["#4f8a8b", "#f2b872"])
    return html.escape(";".join(f"--{name}:{color}" for name, color in zip("abt", colors)))


def card(config, key, app, now):
    e = html.escape
    files, older, status = "", "", "First build is on its way"
    if now:
        (abi, (url, size)), *others = by_phone(now["files"])
        files = (f'<a class="button" href="{e(url)}">Download APK<span class="sr">: {e(app["name"])}</span>'
                 f'<small>{round(size / 10**6)}\u00a0MB</small></a>')
        older = "".join(f' <a href="{e(link)}">Download for {e(ABI_NAMES.get(abi, abi).lower())}</a>.' for abi, (link, _) in others)
        status = (f'<a href="{e(now["page"])}">{e(now["version"])}</a>, '
                  f'<time datetime="{e(now["date"])}">{date.fromisoformat(now["date"]):%d %b %Y}</time>')
    # Same package name as the official app, so Android refuses to replace one with the other.
    clash = app["installed_package"] == app["package"]
    note = ("Needs Morphe MicroG, not an older MicroG. " if app.get("needs_microg")
            else f"Uninstall the official {app['name']} app first. " if clash else "")
    return f"""<li id="{e(key)}" class="glass" style="{paint(app)}">
<div class="top"><span class="tile">{icon(key)}</span><div><h3>{e(app['name'])}</h3><p class="meta">{status}</p></div></div>
<p>{e(app.get('about', ''))}</p>
<p class="note">{e(note)}Patches by <a href="https://github.com/{e(app['patches'])}">{e(app['patches_name'])}</a>.{older}</p>
<div class="get">{files}<a class="button quiet" href="{e(deep_link('app', obtainium_app(config, app)))}">Add to Obtainium<span class="sr">: {e(app['name'])}</span></a></div></li>"""


def news(config, current):
    """The newest build, shown as a notification on the drawn phone."""
    if not current:
        return ""
    key = max(current, key=lambda k: current[k]["date"])
    app = config["apps"][key]
    return (f'<div class="news pane" style="{paint(app)}"><span class="tile">{icon(key)}</span>'
            f'<p><b>{html.escape(app["name"])} updated</b>{html.escape(current[key]["version"])}</p></div>')


def site(config, current, microg=MICROG_PAGE):
    e = html.escape
    apps = config["apps"]
    dock = "".join(f'<a href="#{e(key)}" style="{paint(app)}"><span class="tile">{icon(key)}</span>'
                   f'<span>{e(app["name"])}</span></a>' for key, app in apps.items())
    page = (ROOT / "docs" / "site-template.html").read_text(encoding="utf-8")
    for name, value in {
        "cards": "\n".join(card(config, key, app, current.get(key)) for key, app in apps.items()),
        "dock": dock, "news": news(config, current), "key": icon("microg"),
        "obtainium": OBTAINIUM, "microg_apk": e(microg), "microg": e(deep_link("app", microg_app())),
        "all": e(deep_link("apps", everything(config))), "repo": e(config["repo"]),
    }.items():
        page = page.replace("{{" + name + "}}", value)
    return page


def write(config, offline=False):
    releases = [] if offline else all_releases(config["repo"])
    current = latest(config, releases)
    update_history(config, releases)
    microg = MICROG_PAGE if offline else microg_download()
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    before, rest = text.split(START, 1)
    after = rest.split(END, 1)[1]
    readme.write_text(f"{before}{START}\n{readme_apps(config, current, microg)}\n{END}{after}", encoding="utf-8", newline="\n")
    export = {"apps": everything(config)}
    (ROOT / "obtainium" / "all-apps.json").write_text(json.dumps(export, indent=2) + "\n", encoding="utf-8", newline="\n")
    folder = ROOT / "site"
    shutil.copytree(ROOT / "docs" / "site", folder, dirs_exist_ok=True)
    (folder / "index.html").write_text(site(config, current, microg), encoding="utf-8", newline="\n")
    log(f"Updated the README, Obtainium file and download page ({len(current)} apps published)")
