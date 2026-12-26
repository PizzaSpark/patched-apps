"""Release naming, notes, publishing and pruning."""
import json
import re

from .common import ROOT, WORK, BuildError, gh, log, sha256


def tag_for(key, version, patches_tag, revision=1):
    suffix = f"-r{revision}" if revision > 1 else ""
    return f"{key}-v{version}-p{patches_tag.removeprefix('v')}{suffix}"


def parse_tag(tag, keys):
    """(app key, version, patches version, revision), or None for a tag that is not ours."""
    for key in sorted(keys, key=len, reverse=True):
        match = re.fullmatch(re.escape(key) + r"-v(.+)-p(\d+(?:\.\d+)+)(?:-r(\d+))?", tag)
        if match:
            return key, match[1], match[2], int(match[3] or 1)
    return None


def all_releases(repo):
    """Published releases, newest first."""
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"))
    releases = [r for page in pages for r in page if not r["draft"] and not r["prerelease"]]
    return sorted(releases, key=lambda r: r["published_at"], reverse=True)


def by_app(config, releases):
    grouped = {key: [] for key in config["apps"]}
    for release in releases:
        parsed = parse_tag(release["tag_name"], config["apps"])
        if parsed:
            grouped[parsed[0]].append((parsed, release))
    return grouped


def title(app, version, patches_tag):
    return f"{app['name']} {version} (patches {patches_tag.removeprefix('v')})"


def notes(config, app, meta):
    files = "\n".join(f"| `{f['name']}` | {f['abi']} | `{f['sha256']}` |" for f in meta["files"])
    patches = "\n".join(f"- {name}" for name in meta["patches"])
    microg = ("\n> [!IMPORTANT]\n> Signing in needs [Morphe MicroG 8.0 or newer]"
              "(https://github.com/MorpheApp/MicroG-RE/releases/latest).\n") if app.get("needs_microg") else ""
    return f"""**{app['name']} {meta['version']}** with [{app['patches_name']} patches {meta['patches_tag']}](https://github.com/{app['patches']}/releases/tag/{meta['patches_tag']}) (the link lists what's new). Needs Android {android(meta['min_sdk'])} or newer.
{microg}
| File | For | SHA-256 |
| --- | --- | --- |
{files}

Not sure which file? Almost every phone from the last several years uses `arm64-v8a`.

<details>
<summary>{len(meta['patches'])} patches applied</summary>

{patches}

</details>

<details>
<summary>How this was built</summary>

- Stock app: {app['name']} {meta['version']}, build {meta['stock_code']}, SHA-256 `{meta['stock_sha256']}`, with the developer's official signature verified
- Patcher: `{meta['patcher']}`
- Check that a file came from this repo's workflow: `gh attestation verify FILE.apk -R {config['repo']}`

</details>

Unofficial build. Not affiliated with {app['name']}, Morphe or the patch authors. Patch licences: [NOTICE](https://github.com/{config['repo']}/blob/main/NOTICE.md).
"""


ANDROID = {23: "6", 24: "7", 25: "7.1", 26: "8", 27: "8.1", 28: "9", 29: "10", 30: "11", 31: "12", 32: "12L",
           33: "13", 34: "14", 35: "15", 36: "16", 37: "17"}


def android(sdk):
    return ANDROID.get(sdk, f"API {sdk}")


def publish(config, key):
    """Create the release from a finished build. gh uploads everything before it goes public."""
    app, folder = config["apps"][key], WORK / "release" / key
    meta = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    files = [folder / f["name"] for f in meta["files"]]
    for path, entry in zip(files, meta["files"]):
        if sha256(path) != entry["sha256"]:
            raise BuildError(f"{path.name} changed after it was built")
    body = folder / "notes.md"
    body.write_text(notes(config, app, meta), encoding="utf-8")
    gh("release", "create", meta["tag"], *files, folder / "build.json", "-R", config["repo"],
       "--title", title(app, meta["version"], meta["patches_tag"]), "--notes-file", body)
    log(f"Published {meta['tag']}")
    prune(config, key)


def update_history(config, releases):
    """Keep every combination that built, even after its release is pruned. Newest first."""
    path = ROOT / "history.json"
    history = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    known = {entry["tag"] for entry in history}
    for release in releases:
        tag = release["tag_name"]
        if tag in known or not parse_tag(tag, config["apps"]):
            continue
        if not any(a["name"] == "build.json" for a in release["assets"]):
            continue
        meta = json.loads(gh("release", "download", tag, "-R", config["repo"], "-p", "build.json", "-O", "-"))
        history.append({"date": release["published_at"][:10], "app": parse_tag(tag, config["apps"])[0], "tag": tag,
                        **{k: meta[k] for k in ("version", "stock_code", "patches_tag", "patcher")},
                        "patches": len(meta["patches"])})
    history.sort(key=lambda e: (e["date"], e["tag"]), reverse=True)
    lines = ",\n".join("  " + json.dumps(entry) for entry in history)
    path.write_text(f"[\n{lines}\n]\n" if history else "[]\n", encoding="utf-8", newline="\n")


def prune(config, key):
    mine = by_app(config, all_releases(config["repo"]))[key]
    for _, release in mine[config["keep_releases"]:]:
        gh("release", "delete", release["tag_name"], "-R", config["repo"], "--yes", "--cleanup-tag")
        log(f"Removed old release {release['tag_name']}")
