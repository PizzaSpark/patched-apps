"""Runs the patcher and checks what it produced."""
import json
import shutil

from .apk import inspect, java
from .common import ROOT, WORK, BuildError, log, run


# The patcher signs with the modern APK signature only, which needs Android 7 (API 24).
SIGNATURE_MIN_SDK = 24


def patch(config, app, cli, bundle, stock, abi):
    out = WORK / "release" / app["key"] / f"{app['key']}-{abi}.apk"
    temp = WORK / "tmp" / f"{app['key']}-{abi}"
    report = temp.with_suffix(".json")
    shutil.rmtree(temp, ignore_errors=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    temp.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    report.unlink(missing_ok=True)

    log(f"  Patching for {abi}")
    # No --force and no --continue-on-error: a patch that fails must fail the build.
    args = [java(), "-Xmx4g", "-jar", cli, "patch", "-p", bundle]
    for name in app.get("enable", []):
        args += ["-e", name]
    for name in app.get("disable", []):
        args += ["-d", name]
    args += ["--striplibs", abi, "--keystore", ROOT / config["signing"]["keystore"],
             "--save-original", "OFF", "-t", temp, "-r", report, "-o", out, stock]
    result = run(args)
    shutil.rmtree(temp, ignore_errors=True)
    if not out.exists() or not report.exists():
        raise BuildError("The patcher produced no APK:\n" + result.stdout[-3000:])
    return out, json.loads(report.read_text(encoding="utf-8"))


def applied_patches(report):
    names = [p if isinstance(p, str) else p["name"] for p in report.get("appliedPatches", [])]
    failed = [p if isinstance(p, str) else p.get("name", "?") for p in report.get("failedPatches", [])]
    if failed:
        raise BuildError(f"Patches failed: {', '.join(failed)}")
    if not names:
        raise BuildError("No patches were applied")
    return sorted(names)


def check_output(config, app, path, stock_info, abi):
    info = inspect(path, SIGNATURE_MIN_SDK)
    if info.signers != {config["signing"]["sha256"]}:
        raise BuildError(f"{path.name} is signed with an unexpected key")
    if info.abis != {abi}:
        raise BuildError(f"{path.name} contains {sorted(info.abis)}, expected only {abi}")
    if info.version != stock_info.version:
        raise BuildError(f"{path.name} reports version {info.version}, expected {stock_info.version}")
    expected = app.get("installed_package")
    if expected and info.package != expected:
        raise BuildError(f"Package changed from {expected} to {info.package}; updates would break")
    return info
