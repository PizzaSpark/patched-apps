"""Finds stock APKs: the saved copies first, then APKPure's public API and the Internet Archive.

Every file must carry the developer's own signature (pinned in apps.json) before it is used
or saved, so a source can be unavailable but it can never slip in a modified app.
"""
import base64
import binascii
import json
import os
import re
import shutil
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlparse

from .apk import check_stock, inspect
from .common import WORK, BuildError, download, gh, http_get, log

API = "https://api.pureapk.com/m/v3/cms/app_version?hl=en-US&package_name="
API_HEADERS = {"x-cv": "3172501", "x-sv": "29", "x-gp": "1",
               "x-abis": "arm64-v8a,armeabi-v7a,armeabi,x86,x86_64"}
ARCHIVE = "https://archive.org"
ARCHIVE_COLLECTION = "jhc-apks"  # kept by j-hc for other app builders
MAX_TRIES = 5
CACHE = WORK / "stock"
TAG = "stock"


@dataclass(frozen=True)
class Offer:
    version: str
    code: int | None  # None when the source does not say
    bundle: bool
    size: int
    url: str
    source: str = "APKPure"


def parse_offers(payload):
    """The API answers in protobuf; each download link carries its own version details."""
    offers = {}
    for url in re.findall(rb"https://download\.pureapk\.com/b/[\x21-\x7e]+", payload):
        url = url.decode("ascii")
        fields = parse_qs(urlparse(url).query).get("c", [""])[0].split("|")
        try:
            raw = base64.b64decode(fields[2] + "=" * (-len(fields[2]) % 4))
            meta = parse_qs(raw.decode("utf-8", "replace"))
            code = re.match(r"\d+", meta["vc"][0])
            offer = Offer(meta["vn"][0], int(code[0]), meta["t"][0] != "apk", int(meta["s"][0]), url)
        except (IndexError, KeyError, TypeError, ValueError, binascii.Error):
            continue
        offers.setdefault((offer.version, offer.code, offer.bundle, offer.size), offer)
    return list(offers.values())


def archive_offers(item, files, package, version):
    """Files of one Internet Archive item that are named after this exact app version."""
    name = re.compile(re.escape(package) + r"[-_]" + re.escape(version) + r"(?:-(\d{6,}))?(?![\d.]).*\.(apk|apkm|xapk|apks)$")
    offers = []
    for file in files:
        if match := name.match(file["name"].rsplit("/", 1)[-1]):
            offers.append(Offer(version, int(match[1]) if match[1] else None, match[2] != "apk",
                                int(file.get("size", 0)), f"{ARCHIVE}/download/{item}/{quote(file['name'])}",
                                "Internet Archive"))
    return offers


def from_apkpure(package, version):
    with http_get(API + package, API_HEADERS) as response:
        return [o for o in parse_offers(response.read()) if o.version == version]


def from_archive(package, version):
    # Only this curated collection: anyone can upload to the Archive under any name.
    with http_get(f"{ARCHIVE}/metadata/{ARCHIVE_COLLECTION}") as response:
        return archive_offers(ARCHIVE_COLLECTION, json.load(response).get("files", []), package, version)


SOURCES = {"APKPure": from_apkpure, "Internet Archive": from_archive}


def list_offers(package, version):
    """Everything on offer for one version. A source that is down is skipped."""
    offers = []
    for name, source in SOURCES.items():
        try:
            offers += source(package, version)
        except (OSError, ValueError, KeyError) as error:
            log(f"  {name} is unavailable: {error}")
    return offers


def file_name(app, info):
    return f"{app['package']}_{info.version}_{info.version_code}_{'-'.join(sorted(info.abis))}" + \
        (".xapk" if info.bundle else ".apk")


class SavedCopies:
    """Stock APKs kept in a private repo's release, so each version is only downloaded once."""

    def __init__(self):
        self.repo = os.environ.get("STOCK_REPO")
        self.token = os.environ.get("STOCK_TOKEN")
        self._names = None

    def names(self):
        if self._names is None:
            self._names = {p.name for p in CACHE.glob("*") if p.suffix in (".apk", ".xapk")}
            if self.repo:
                try:
                    out = gh("release", "view", TAG, "-R", self.repo, "--json", "assets",
                             "--jq", ".assets[].name", token=self.token)
                    self._names |= set(out.split())
                except BuildError as error:
                    log(f"  Saved copies are unavailable: {str(error).splitlines()[-1]}")
        return self._names

    def fetch(self, name):
        path = CACHE / name
        if not path.exists():
            CACHE.mkdir(parents=True, exist_ok=True)
            gh("release", "download", TAG, "-R", self.repo, "-p", name, "-D", CACHE, token=self.token)
        return path

    def prepare(self):
        """Create the release if needed. Only the plan job does this: parallel jobs would each make one."""
        private = gh("api", f"repos/{self.repo}", "--jq", ".private", token=self.token).strip()
        if private != "true":
            raise BuildError(f"{self.repo} must be private: it holds untouched copies of other people's apps")
        tags = gh("api", "--paginate", f"repos/{self.repo}/releases", "--jq", ".[].tag_name", token=self.token)
        if TAG not in tags.split():
            gh("release", "create", TAG, "-R", self.repo, "--title", "Stock APKs",
               "--notes", "Verified original APKs, reused by the builder.", token=self.token)

    def save(self, path):
        if not self.repo or path.name in self.names():
            return
        private = gh("api", f"repos/{self.repo}", "--jq", ".private", token=self.token).strip()
        if private != "true":
            raise BuildError(f"{self.repo} must be private: it holds untouched copies of other people's apps")
        gh("release", "upload", TAG, path, "-R", self.repo, token=self.token)
        self._names.add(path.name)
        log(f"  Saved {path.name} for later builds")


def find(app, target, saved):
    """A verified stock file for this exact version, or None."""
    abis = app["abis"]
    prefix = f"{app['package']}_{target.version}_"
    for name in sorted(n for n in saved.names() if n.startswith(prefix)):
        if name.endswith(".xapk") and "bundle" not in app["file_types"]:
            continue
        try:
            path = saved.fetch(name)
            info = inspect(path)
            check_stock(info, app, target, abis)
            log(f"  Using the saved copy {name}")
            return path, info
        except BuildError as error:
            log(f"  Skipped saved copy {name}: {error}")

    codes = target.allowed_codes(abis)
    order = app["file_types"]
    usable = [o for o in list_offers(app["package"], target.version)
              if ("bundle" if o.bundle else "apk") in order
              and (codes is None or o.code is None or o.code in codes)]
    # Preferred file type first, then source order. For the same source, newest build first.
    sources = list(SOURCES)
    usable.sort(key=lambda o: (order.index("bundle" if o.bundle else "apk"), sources.index(o.source), -(o.code or 0)))
    for number, offer in enumerate(usable[:MAX_TRIES]):
        kind = "bundle" if offer.bundle else "APK"
        log(f"  Downloading {target.version} ({kind}, {offer.size // 10**6} MB) from {offer.source}")
        partial = CACHE / f"candidate-{app['key']}-{number}"
        try:
            download(offer.url, partial)
            info = inspect(partial)
            check_stock(info, app, target, abis)
        except (BuildError, OSError) as error:
            log(f"  Rejected: {error}")
            partial.unlink(missing_ok=True)
            continue
        path = CACHE / file_name(app, info)
        partial.replace(path)
        log(f"  Verified the official signature of {app['name']} {info.version}")
        try:
            saved.save(path)
        except BuildError as error:
            log(f"  Could not save a copy, continuing: {error}")
        return path, info
    return None


def add(config, source, saved):
    """Import an APK you already have, after the same checks as any download."""
    info = inspect(source)
    app = next((a for a in config["apps"].values() if a["package"] == info.package), None)
    if not app:
        raise BuildError(f"{info.package} is not an app in apps.json")
    check_stock(info, app)
    CACHE.mkdir(parents=True, exist_ok=True)
    saved.names()
    path = CACHE / file_name(app, info)
    shutil.copyfile(source, path)
    log(f"Verified {app['name']} {info.version} build {info.version_code}")
    saved.save(path)
    return path


def tidy(config, saved):
    """Files uploaded by hand can have any name: check each one, then save it under its proper name."""
    if not saved.repo:
        return
    saved.prepare()
    known = tuple(a["package"] + "_" for a in config["apps"].values())
    for name in sorted(saved.names()):
        if name.startswith(known) or not name.endswith((".apk", ".apkm", ".xapk", ".apks")):
            continue
        try:
            add(config, saved.fetch(name), saved)
        except BuildError as error:
            log(f"::warning::Left {name} alone: {error}")
            continue
        gh("release", "delete-asset", TAG, name, "-R", saved.repo, "--yes", token=saved.token)
        (CACHE / name).unlink(missing_ok=True)
