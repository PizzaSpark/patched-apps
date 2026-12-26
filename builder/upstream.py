"""Reads patch releases and the app versions they support."""
import json
from dataclasses import dataclass

from .common import WORK, BuildError, gh, gh_json, log, sha256

ABI_KEYS = {"arm64-v8a": "ARM64_V8A", "armeabi-v7a": "ARMEABI_V7A", "x86": "X86", "x86_64": "X86_64"}


@dataclass(frozen=True)
class Target:
    version: str
    version_codes: dict  # empty means any build of this version
    min_sdk: int | None = None

    def allowed_codes(self, abis):
        """Build codes that can serve every ABI in `abis`; None means any."""
        if not self.version_codes:
            return None
        return {self.version_codes[ABI_KEYS[a]] for a in abis if ABI_KEYS[a] in self.version_codes}


def version_key(version):
    parts, number = [], ""
    for char in version + ".":
        if char.isdigit():
            number += char
        elif number:
            parts.append(int(number))
            number = ""
    return parts


def parse_targets(patch_list, package, target_name=None):
    """Stable (non-experimental) versions, newest first."""
    found = {}
    for patch in patch_list["patches"]:
        compatible = patch.get("compatibility") or patch.get("compatiblePackages") or []
        if not isinstance(compatible, list):
            continue
        for entry in compatible:
            if entry.get("packageName") != package or (target_name and entry.get("name") != target_name):
                continue
            for item in entry.get("targets") or []:
                if item.get("isExperimental", item.get("experimental")) or not item.get("version"):
                    continue
                found[item["version"]] = Target(item["version"], item.get("versionCodes") or {}, item.get("minSdk"))
    if not found:
        raise BuildError(f"The patch list names no stable version for {package}")
    return sorted(found.values(), key=lambda t: version_key(t.version), reverse=True)


def pick_release(repo, pinned=None):
    """The latest stable release, or a pinned one while the latest is broken."""
    return gh_json(f"repos/{repo}/releases/" + (f"tags/{pinned}" if pinned else "latest"))


def recent_releases(repo, pinned=None, limit=6):
    """Stable releases, newest first."""
    if pinned:
        return [pick_release(repo, pinned)]
    found = [r for r in gh_json(f"repos/{repo}/releases?per_page=60") if not r["draft"] and not r["prerelease"]]
    return sorted(found, key=lambda r: version_key(r["tag_name"]), reverse=True)[:limit]


def patch_list(repo, tag):
    return json.loads(gh("api", f"repos/{repo}/contents/patches-list.json?ref={tag}",
                         "-H", "Accept: application/vnd.github.raw"))


def fetch_asset(repo, release, suffix):
    """Download one release asset and check it against GitHub's recorded digest."""
    assets = [a for a in release["assets"] if a["name"].endswith(suffix)]
    if len(assets) != 1:
        raise BuildError(f"Expected one {suffix} file in {repo} {release['tag_name']}, found {len(assets)}")
    asset = assets[0]
    target = WORK / "tools" / repo.replace("/", "_") / release["tag_name"] / asset["name"]
    if not target.exists():
        log(f"Downloading {asset['name']} from {repo}")
        gh("release", "download", release["tag_name"], "-R", repo, "-p", asset["name"],
           "-D", target.parent, "--clobber")
    digest = asset.get("digest") or ""
    if digest.startswith("sha256:") and sha256(target) != digest[7:]:
        target.unlink()
        raise BuildError(f"{asset['name']} does not match GitHub's digest")
    return target
