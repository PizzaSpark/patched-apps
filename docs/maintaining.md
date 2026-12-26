# Maintaining this repo

## How a build works

1. Every three hours, **Build apps** compares each app's newest stable patch release with what's published here.
2. For each app that's behind, it takes the newest version the patches support as stable.
3. It looks for that original app in the saved copies, then on APKPure, then in [j-hc's collection](https://archive.org/details/jhc-apks) on the Internet Archive. The file must carry the official developer signature listed in `apps.json`. If nobody has the version, it tries older supported versions, then older patch releases, but never goes below what's already published.
4. It patches, checks the result (key, package name, version, processor type), and publishes a release.
5. It updates the README app list, the Obtainium file and the download page.

If something can't be built, one issue named "Build problem: APP" opens. It closes itself once the app builds again.

## First-time setup

1. Push this folder to a public GitHub repo. Change `PizzaSpark/patched-apps` in `apps.json` and `README.md` to your repo, and the download page link in `README.md`.
2. In **Settings > Actions > General**, allow workflows read and write access.
3. Create a second, **private** repo for saved original APKs, with at least one commit in it (a README is enough).
4. Create a fine-grained token that can only access that private repo, with **Contents: read and write**.
5. In the public repo, under **Settings > Secrets and variables > Actions**, add the variable `STOCK_REPO` (`you/private-repo`) and the secret `STOCK_TOKEN`.
6. Optional download page: in **Settings > Pages**, set the source to GitHub Actions, then add the variable `PAGES` with the value `true`.
7. Run **Build apps**.

The builder works without steps 3 to 5, but then downloads every original app again and can't use ones you add. It refuses to save to a public repo.

## Adding a stock APK

This is optional. It helps when no source has the exact version the newest patches want. The issue or the log names the version. Some apps also need an exact build number, which the patch author lists.

Get the file (`.apk`, `.apkm` or `.xapk`), then either:

- upload it to the release tagged `stock` in the private repo, with any file name. If there's no such release yet, create it with that tag. The next run checks and renames the file.
- or run `python -m builder stock-add FILE` on your computer with `STOCK_REPO` set.

Files not signed by the official developer are refused. APKMirror isn't automated because it blocks automated downloads, and working around that is the part that keeps breaking in similar projects.

## When a new version breaks something

`history.json` lists every combination that built: app version, build number, patch version and patcher. "Built" means it passed all the checks here, not that every feature was tried on a phone.

To go back to an earlier combination, find the last good line for that app, then:

- set `"pin_patches": "v2.7.0"` on the app in `apps.json` to stay on that patch release
- or set `"pin_patcher": "v2.8.0"` at the top level if the patcher itself is the problem

Then run **Build apps** for that app with **force** ticked. Remove the pin once the problem is fixed upstream.

## Changing an app

Everything is in `apps.json`:

| Setting | Meaning |
| --- | --- |
| `package` / `installed_package` | Name of the original app / of the patched app. A build that changes the second one is stopped, because updates would break. |
| `patches` | GitHub repo with the patch releases. It needs a `patches-list.json`. |
| `target_name` | Only use versions listed under this name. X uses it to pick NewX over the old Twitter patches. |
| `abis` | Processor types to build. |
| `file_types` | Original file types to accept, preferred first. |
| `min_version` | Never build anything older than this. |
| `signers` | SHA-256 of the official developer certificates. |
| `about` / `colors` | Description and colours on the download page: the first tints the card and icon, and an optional third replaces it on the icon. |
| `enable` / `disable` | Patch names to add to, or remove from, the author's defaults. |

For a new app, also add its key to the `app` list in `.github/workflows/build.yml` and its icon as `docs/site/icons/KEY.svg`. Then run `python docs/banner/render.py` to draw its README card (needs Edge or Chrome). Run it again whenever you change an app's name, description or colours. Get the certificate from a copy you trust, and compare it with a second source.

## Running it on your computer

You need Python 3.11+, Java 21, the GitHub CLI (signed in) and Android build-tools with `ANDROID_HOME` set. If your default Java is older, point `BUILD_JAVA_HOME` at Java 21.

```
python -m unittest discover -s tests
python -m builder build x --offline
```

Results go to `work/release/`. Nothing is published.

## The signing key

`keystore/fioren-compat.keystore` is FiorenMas's public Morphe key, used since late April 2026. Keep it for as long as people should be able to switch without uninstalling. Changing it forces everyone to uninstall and reinstall. For a private fork, replace the file and the `sha256` in `apps.json`.
