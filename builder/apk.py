"""Inspects and verifies APK files and split bundles with the Android build tools."""
import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .common import BuildError, run


@dataclass(frozen=True)
class ApkInfo:
    package: str
    version: str
    version_code: int
    min_sdk: int
    abis: frozenset
    signers: frozenset
    bundle: bool
    label: str = ""


def java():
    home = os.environ.get("BUILD_JAVA_HOME") or os.environ.get("JAVA_HOME")
    return str(Path(home) / "bin" / "java") if home else "java"


def build_tools():
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not home:
        raise BuildError("ANDROID_HOME is not set")
    versions = [p for p in (Path(home) / "build-tools").iterdir() if (p / "lib" / "apksigner.jar").exists()]
    if not versions:
        raise BuildError("No Android build-tools with apksigner found")
    return max(versions, key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)])


def signers(apk, min_sdk=None):
    """SHA-256 digests of the certificates that signed this APK. Raises if it is not validly signed."""
    floor = ["--min-sdk-version", min_sdk] if min_sdk else []
    out = run([java(), "-jar", build_tools() / "lib" / "apksigner.jar", "verify", "--print-certs", *floor, apk]).stdout
    found = frozenset(re.findall(r"^(?!Source Stamp).*certificate SHA-256 digest: ([0-9a-f]{64})", out, re.M))
    if not found:
        raise BuildError(f"No signer found in {Path(apk).name}")
    return found


def native_abis(names):
    return {m[1] for n in names if (m := re.match(r"lib/([^/]+)/[^/]+\.so$", n))}


def badging(apk):
    tool = shutil.which("aapt2", path=str(build_tools()))
    if not tool:
        raise BuildError("aapt2 is missing from the Android build-tools")
    out = run([tool, "dump", "badging", apk]).stdout
    package = re.search(r"^package: name='([^']*)' versionCode='(\d+)' versionName='([^']*)'", out, re.M)
    if not package:
        raise BuildError(f"Cannot read the manifest of {Path(apk).name}")
    sdk = re.search(r"^(?:minSdkVersion|sdkVersion):'(\d+)'", out, re.M)
    label = re.search(r"^application-label:'(.*)'", out, re.M)
    return package[1], int(package[2]), package[3], int(sdk[1]) if sdk else 1, label[1] if label else ""


def inspect(path, min_sdk=None):
    """Read an APK, or a bundle (.xapk/.apkm/.apks) whose every split must share one signer.

    `min_sdk` limits the signature check to that Android API level and newer.
    """
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as error:
        raise BuildError(f"{Path(path).name} is not a valid APK or bundle") from error
    with archive:
        names = archive.namelist()
        if "AndroidManifest.xml" in names:
            package, code, version, sdk, label = badging(path)
            return ApkInfo(package, version, code, sdk, frozenset(native_abis(names)), signers(path, min_sdk), False, label)

        parts = [n for n in names if n.endswith(".apk")]
        if not parts:
            raise BuildError(f"{Path(path).name} contains no APK")
        with tempfile.TemporaryDirectory() as folder:
            base, abis, certs = None, set(), None
            for index, name in enumerate(parts):
                split = Path(folder) / f"{index}.apk"  # never trust names from the archive
                with archive.open(name) as source, split.open("wb") as target:
                    shutil.copyfileobj(source, target, 1 << 20)
                found = signers(split)
                if certs is not None and found != certs:
                    raise BuildError(f"{Path(path).name} mixes files from different signers")
                certs = found
                with zipfile.ZipFile(split) as inner:
                    abis |= native_abis(inner.namelist())
                    is_base = any(re.fullmatch(r"classes\d*\.dex", n) for n in inner.namelist())
                if is_base:
                    details = badging(split)
                    # Feature splits carry code too; the real base is the one with an app label.
                    if base is None or (details[4] and not base[4]):
                        base = details
                split.unlink()
            if base is None:
                raise BuildError(f"{Path(path).name} has no base APK")
            package, code, version, sdk, label = base
            return ApkInfo(package, version, code, sdk, frozenset(abis), certs, True, label)


def check_stock(info, app, target=None, abis=()):
    """Reject anything that is not the untouched official app we asked for."""
    if info.package != app["package"]:
        raise BuildError(f"wrong package {info.package}")
    if not info.signers <= set(app["signers"]):
        raise BuildError(f"not signed by the official developer ({', '.join(sorted(info.signers))})")
    if target:
        if info.version != target.version:
            raise BuildError(f"wrong version {info.version}")
        codes = target.allowed_codes(abis)
        if codes is not None and info.version_code not in codes:
            raise BuildError(f"build {info.version_code} is not supported (need {sorted(codes)})")
    missing = set(abis) - info.abis
    if missing:
        raise BuildError(f"no native code for {', '.join(sorted(missing))}")
