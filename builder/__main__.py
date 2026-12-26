"""Command line: python -m builder <command>. See docs/maintaining.md."""
import argparse
import json
import os
import sys

from . import pages, patching, releases, stock, upstream
from .common import WORK, BuildError, load_config, log, log_resources, sha256

def output(name, value):
    log(f"{name}={value}")
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def candidates(app, patches_tag):
    targets = upstream.parse_targets(upstream.patch_list(app["patches"], patches_tag),
                                     app["package"], app.get("target_name"))
    floor = upstream.version_key(app.get("min_version", "0"))
    return [t for t in targets if upstream.version_key(t.version) >= floor]


def released_with(history, patches_tag):
    """App versions already published with this patch release."""
    return {p[1]: max(q[3] for q, _ in history if q[1] == p[1] and q[2] == p[2])
            for p, _ in history if p[2] == patches_tag.removeprefix("v")}


def plan(config, only, force):
    """Which apps have a newer patch release, or a newer supported version, than we published."""
    history = releases.by_app(config, releases.all_releases(config["repo"]))
    todo = []
    for key, app in config["apps"].items():
        if only and key != only:
            continue
        try:
            tag = upstream.pick_release(app["patches"], app.get("pin_patches"))["tag_name"]
            targets = candidates(app, tag)
        except BuildError as error:
            # Let this app's own job fail and report it, so the other apps still build.
            log(f"::warning::{key}: {str(error).splitlines()[-1]}")
            todo.append(key)
            continue
        if force or not targets or targets[0].version not in released_with(history[key], tag):
            todo.append(key)
        log(f"{key}: patches {tag}, {'build' if key in todo else 'up to date'}")
    output("apps", json.dumps(todo))


def choose(app, history, force):
    """(patch release, stock file, stock info, waiting) for the newest build we can make.

    When no source has the version the latest patches need, step down to an older patch release,
    but never to one older than what is already published. `waiting` says a newer build is pending.
    """
    published = max((upstream.version_key(p[2]) for p, _ in history), default=[])
    saved, waiting = stock.SavedCopies(), False
    for release in upstream.recent_releases(app["patches"], app.get("pin_patches")):
        tag = release["tag_name"]
        if waiting and (upstream.version_key(tag) < published or
                        upstream.version_key(tag) == published and not force):
            break
        try:
            targets = candidates(app, tag)
        except BuildError as error:
            if not waiting:
                raise
            log(f"Skipping patches {tag}: {str(error).splitlines()[-1]}")
            continue
        done = released_with(history, tag)
        log(f"{app['name']}: patches {tag}, supports {', '.join(t.version for t in targets) or 'nothing usable'}")
        for target in targets:
            if target.version in done and not force:
                log("Nothing newer to build")
                return None, None, None, waiting
            if found := stock.find(app, target, saved):
                return release, *found, waiting
            log(f"  No stock APK found for {target.version}")
            if not waiting:
                log(f"::warning::{app['name']} is waiting for a stock APK of {target.version}")
            waiting = True
        waiting = True
    return None, None, None, True


def build(config, key, force, offline):
    app = config["apps"][key]
    history = [] if offline else releases.by_app(config, releases.all_releases(config["repo"]))[key]
    release, path, info, waiting = choose(app, history, force)
    output("waiting", str(waiting).lower())
    if not release:
        output("built", "false")
        return
    tag = release["tag_name"]
    done = released_with(history, tag)
    patcher = upstream.fetch_asset("MorpheApp/morphe-desktop", upstream.pick_release(
        "MorpheApp/morphe-desktop", config.get("pin_patcher")), "-all.jar")
    bundle = upstream.fetch_asset(app["patches"], release, ".mpp")
    files, names, result = [], None, None
    for abi in app["abis"]:
        apk, report = patching.patch(config, app, patcher, bundle, path, abi)
        names = patching.applied_patches(report)
        result = patching.check_output(config, app, apk, info, abi)
        files.append({"name": apk.name, "abi": abi, "sha256": sha256(apk), "size": apk.stat().st_size})
        log(f"  Built {apk.name} ({apk.stat().st_size // 10**6} MB, {len(names)} patches)")
        log_resources()
    meta = {"tag": releases.tag_for(key, info.version, tag, done.get(info.version, 0) + 1),
            "version": info.version, "patches_tag": tag, "package": result.package, "min_sdk": max(result.min_sdk, patching.SIGNATURE_MIN_SDK),
            "stock_code": info.version_code, "stock_sha256": sha256(path), "patcher": patcher.name,
            "patches": names, "files": files}
    (WORK / "release" / key / "build.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    output("built", "true")
    output("tag", meta["tag"])


def main():
    parser = argparse.ArgumentParser(prog="python -m builder", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("plan", help="list the apps that need a build")
    p.add_argument("--app")
    p.add_argument("--force", action="store_true")
    p = commands.add_parser("build", help="build one app")
    p.add_argument("app")
    p.add_argument("--force", action="store_true", help="rebuild even if already published")
    p.add_argument("--offline", action="store_true", help="ignore this repo's published releases (local testing)")
    p = commands.add_parser("publish", help="publish a finished build")
    p.add_argument("app")
    p = commands.add_parser("stock-add", help="check an APK you already have and save it for builds")
    p.add_argument("file")
    commands.add_parser("stock-tidy", help="check and rename files dropped into the stock release by hand")
    p = commands.add_parser("pages", help="update the README app list, Obtainium file and download page")
    p.add_argument("--offline", action="store_true")
    args = parser.parse_args()

    config = load_config()
    if getattr(args, "app", None) and args.app not in config["apps"]:
        parser.error(f"unknown app {args.app}; choose from {', '.join(config['apps'])}")
    try:
        if args.command == "plan":
            plan(config, args.app, args.force)
        elif args.command == "build":
            build(config, args.app, args.force, args.offline)
        elif args.command == "publish":
            releases.publish(config, args.app)
        elif args.command == "stock-add":
            stock.add(config, args.file, stock.SavedCopies())
        elif args.command == "stock-tidy":
            stock.tidy(config, stock.SavedCopies())
        elif args.command == "pages":
            pages.write(config, args.offline)
    except BuildError as error:
        lines = str(error).splitlines()
        log("::error::" + " ".join(dict.fromkeys([lines[0], lines[-1]])))  # what failed, and why
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
