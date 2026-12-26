"""Shared helpers: configuration, processes, HTTP and hashing."""
import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path(os.environ.get("BUILD_DIR") or ROOT / "work")
USER_AGENT = "apk-builder/1.0"


class BuildError(Exception):
    """A problem that must stop this app's build."""


def log(message):
    print(message, flush=True)


def load_config():
    config = json.loads((ROOT / "apps.json").read_text(encoding="utf-8"))
    config["repo"] = os.environ.get("GITHUB_REPOSITORY") or config["repo"]
    for key, app in config["apps"].items():
        app["key"] = key
    return config


def run(args, check=True, env=None):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", env=env)
    if check and result.returncode:
        tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-40:])
        raise BuildError(f"{Path(str(args[0])).name} failed ({result.returncode}):\n{tail}")
    return result


def gh(*args, token=None):
    env = dict(os.environ, GH_TOKEN=token) if token else None
    return run(["gh", *args], env=env).stdout


def gh_json(path):
    return json.loads(gh("api", path))


def http_get(url, headers=None, timeout=30):
    """One polite request with an honest user agent. Retries server errors, never a refusal."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    for attempt in range(3):
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            if error.code < 500 or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(3 * (attempt + 1))


def download(url, target, headers=None, limit=900):
    """Stalls end after the socket timeout, slow downloads after `limit` seconds."""
    deadline = time.monotonic() + limit
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    with http_get(url, headers) as response, partial.open("wb") as out:
        expected = response.headers.get("Content-Length")
        while chunk := response.read(1 << 20):
            out.write(chunk)
            if time.monotonic() > deadline:
                raise BuildError(f"Download took longer than {limit // 60} minutes")
    if expected and partial.stat().st_size != int(expected):
        partial.unlink()
        raise BuildError(f"Incomplete download: {target.name}")
    partial.replace(target)
    return target


def sha256(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def log_resources():
    """Peak memory of any single tool so far, and free disk. Memory is only available on Linux."""
    free = shutil.disk_usage(WORK).free / 1e9
    try:
        import resource
        peak = f"{resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1e6:.1f} GB peak memory, "
    except ImportError:
        peak = ""
    log(f"  Resources: {peak}{free:.0f} GB disk free")
