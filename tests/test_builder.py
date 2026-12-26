import base64
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote, unquote

from builder import __main__ as cli
from builder import pages, patching, releases, stock, upstream
from builder.apk import ApkInfo, check_stock
from builder.common import BuildError, load_config

CONFIG = load_config()
SIGNER = CONFIG["apps"]["x"]["signers"][0]


def patch_list(*targets, package="com.twitter.android", name="NewX"):
    return {"patches": [{"name": "a", "compatiblePackages": [
        {"packageName": package, "name": name, "targets": list(targets)}]}]}


def info(**changes):
    values = dict(package="com.twitter.android", version="12.53.0-prod.01", version_code=1, min_sdk=29,
                  abis=frozenset({"arm64-v8a"}), signers=frozenset({SIGNER}), bundle=True)
    return ApkInfo(**{**values, **changes})


def offer_url(version, code, kind, size=10):
    raw = base64.b64encode(f"t={kind}&s={size}&vn={version}&vc={code}".encode()).decode().rstrip("=")
    return f"https://download.pureapk.com/b/X/abc?_fn=x&c={quote('1|SOCIAL|' + raw)}"


class Targets(unittest.TestCase):
    def test_newest_stable_first_and_experimental_ignored(self):
        data = patch_list({"version": "12.9.0"}, {"version": "12.53.0"}, {"version": "12.60.0", "isExperimental": True})
        self.assertEqual([t.version for t in upstream.parse_targets(data, "com.twitter.android")], ["12.53.0", "12.9.0"])

    def test_old_twitter_patches_are_not_used_for_newx(self):
        data = patch_list({"version": "99.0"}, name="Twitter")
        data["patches"] += patch_list({"version": "12.53.0"})["patches"]
        found = upstream.parse_targets(data, "com.twitter.android", "NewX")
        self.assertEqual([t.version for t in found], ["12.53.0"])

    def test_second_patch_list_format(self):
        data = {"patches": [{"compatiblePackages": {"p": ["1"]}, "compatibility": [
            {"packageName": "p", "targets": [{"version": "1", "experimental": False, "versionCodes": {"ARM64_V8A": 7}}]}]}]}
        self.assertEqual(upstream.parse_targets(data, "p")[0].allowed_codes(["arm64-v8a"]), {7})

    def test_unknown_app_is_an_error(self):
        with self.assertRaises(BuildError):
            upstream.parse_targets(patch_list({"version": "1"}), "other")


class Stock(unittest.TestCase):
    app = CONFIG["apps"]["x"]
    target = upstream.Target("12.53.0-prod.01", {})

    def test_genuine_app_is_accepted(self):
        check_stock(info(), self.app, self.target, ["arm64-v8a"])

    def test_bad_files_are_rejected(self):
        bad = {"signer": info(signers=frozenset({"0" * 64})), "extra signer": info(signers=frozenset({SIGNER, "0" * 64})),
               "package": info(package="evil"), "version": info(version="1"), "abi": info(abis=frozenset({"x86"}))}
        for name, value in bad.items():
            with self.subTest(name), self.assertRaises(BuildError):
                check_stock(value, self.app, self.target, ["arm64-v8a"])

    def test_wrong_build_code_is_rejected(self):
        target = upstream.Target("12.53.0-prod.01", {"ARM64_V8A": 5})
        with self.assertRaises(BuildError):
            check_stock(info(version_code=6), self.app, target, ["arm64-v8a"])

    def test_offers_are_read_and_junk_is_skipped(self):
        payload = b"\x0a\x12" + offer_url("1.2", "34", "xapk").encode() + b"\x00\x01" \
            + offer_url("1.2", "35\x11", "apk").encode() + b"\x00https://download.pureapk.com/b/X/abc?c=junk\x00"
        self.assertEqual([(o.version, o.code, o.bundle) for o in stock.parse_offers(payload)],
                         [("1.2", 34, True), ("1.2", 35, False)])

    def test_archive_files_match_exact_version_only(self):
        files = [{"name": f"apks/p/{n}", "size": "5"} for n in (
            "p-1.2.3-all.apk", "p-1.2.30-all.apk", "p-1.2.3.4-all.apk", "q-1.2.3-all.apk", "p-1.2.3-all.txt")]
        files.append({"name": "p_1.2.3-386421780_2dpi_abc_apkmirror.com.apkm", "size": "6"})
        offers = stock.archive_offers("item", files, "p", "1.2.3")
        self.assertEqual([(o.code, o.bundle) for o in offers], [(None, False), (386421780, True)])

    def test_next_source_is_used_when_one_is_down_or_serves_a_fake(self):
        good = stock.Offer(self.target.version, None, True, 1, "good", "Internet Archive")
        fake = stock.Offer(self.target.version, 1, True, 1, "fake", "APKPure")
        saved = mock.Mock(**{"names.return_value": set()})
        for first in (mock.Mock(side_effect=OSError("down")), mock.Mock(return_value=[fake])):
            seen = []
            def fetch(url, path):
                seen.append(url)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"")
            def look(path):
                return info(signers=frozenset({"0" * 64})) if seen[-1] == "fake" else info()
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(stock, "CACHE", Path(folder)), \
                    mock.patch.object(stock, "download", fetch), mock.patch.object(stock, "inspect", look), \
                    mock.patch.object(stock, "SOURCES", {"APKPure": first, "Internet Archive": lambda *a: [good]}):
                self.assertIsNotNone(stock.find(self.app, self.target, saved))
            self.assertEqual(seen[-1], "good")

    def test_saved_copy_is_used_before_downloading(self):
        saved = mock.Mock()
        saved.names.return_value = {"com.twitter.android_12.53.0-prod.01_1_arm64-v8a.xapk"}
        with mock.patch.object(stock, "inspect", return_value=info()), mock.patch.object(stock, "download") as fetch:
            self.assertEqual(stock.find(self.app, self.target, saved)[1], info())
            fetch.assert_not_called()


class Patching(unittest.TestCase):
    def test_no_patches_or_failed_patches_stop_the_build(self):
        for report in ({"appliedPatches": []}, {"appliedPatches": ["a"], "failedPatches": [{"name": "b"}]}):
            with self.subTest(report), self.assertRaises(BuildError):
                patching.applied_patches(report)


class Releases(unittest.TestCase):
    def test_tags_round_trip(self):
        for key, version in (("youtube", "21.35.448"), ("youtube-music", "9.35.54"), ("x", "12.53.0-prod.01")):
            for revision in (1, 2):
                tag = releases.tag_for(key, version, "v2.8.0", revision)
                self.assertEqual(releases.parse_tag(tag, CONFIG["apps"]), (key, version, "2.8.0", revision))
        self.assertIsNone(releases.parse_tag("stock", CONFIG["apps"]))


class Plan(unittest.TestCase):
    def run_plan(self, published=()):
        def pick(repo, pinned=None):
            if "tiktok" in repo:
                raise BuildError("source is down")
            return {"tag_name": "v3.0.0"}
        found = [{"tag_name": t} for t in published]
        with mock.patch.object(upstream, "pick_release", pick), mock.patch.object(cli, "output") as out, \
                mock.patch.object(cli, "candidates", return_value=[upstream.Target("2.0", {}), upstream.Target("1.0", {})]), \
                mock.patch.object(releases, "all_releases", return_value=found):
            cli.plan(CONFIG, None, False)
        return json.loads(out.call_args[0][1])

    def test_one_broken_source_does_not_stop_the_others(self):
        self.assertEqual(self.run_plan(), list(CONFIG["apps"]))

    def test_only_outdated_apps_are_built(self):
        done = ["youtube-v2.0-p3.0.0", "x-v1.0-p3.0.0", "youtube-music-v2.0-p2.9.0", "instagram-v2.0-p3.0.0-r2"]
        self.assertEqual(self.run_plan(done), ["youtube-music", "tiktok", "x"])


class Choose(unittest.TestCase):
    app = CONFIG["apps"]["instagram"]

    def choose(self, available, published=(), force=False):
        rels = [{"tag_name": t} for t in ("v3.0.0", "v2.0.0", "v1.0.0")]
        need = {"v3.0.0": "30.0", "v2.0.0": "20.0", "v1.0.0": "10.0"}
        history = [(releases.parse_tag(t, CONFIG["apps"]), {}) for t in published]
        with mock.patch.object(upstream, "recent_releases", return_value=rels), \
                mock.patch.object(cli, "candidates", lambda app, tag: [upstream.Target(need[tag], {})]), \
                mock.patch.object(stock, "find", lambda app, t, saved: ("file", "info") if t.version in available else None):
            release, _, _, waiting = cli.choose(self.app, history, force)
        return release and release["tag_name"], waiting

    def test_latest_is_used_when_available(self):
        self.assertEqual(self.choose({"30.0", "20.0"}), ("v3.0.0", False))

    def test_steps_down_to_older_patches(self):
        self.assertEqual(self.choose({"20.0", "10.0"}), ("v2.0.0", True))

    def test_never_goes_below_or_repeats_what_is_published(self):
        self.assertEqual(self.choose({"20.0", "10.0"}, ["instagram-v20.0-p2.0.0"]), (None, True))
        self.assertEqual(self.choose({"10.0"}, ["instagram-v20.0-p2.0.0"]), (None, True))

    def test_moves_up_when_the_file_appears(self):
        self.assertEqual(self.choose({"30.0"}, ["instagram-v20.0-p2.0.0"]), ("v3.0.0", False))

    def test_nothing_to_do_or_nothing_available(self):
        self.assertEqual(self.choose({"30.0"}, ["instagram-v30.0-p3.0.0"]), (None, False))
        self.assertEqual(self.choose(set()), (None, True))


class Obtainium(unittest.TestCase):
    def test_each_app_only_sees_its_own_releases(self):
        for app in CONFIG["apps"].values():
            settings = json.loads(pages.obtainium_app(CONFIG, app)["additionalSettings"])
            matches = [other["key"] for other in CONFIG["apps"].values()
                       if re.search(settings["filterReleaseTitlesByRegEx"], releases.title(other, "12.5.0", "v1.0.0"))]
            self.assertEqual(matches, [app["key"]])
            for abi in app["abis"]:
                self.assertRegex(f"{app['key']}-{abi}.apk", settings["apkFilterRegEx"])

    def test_link_decodes_to_the_same_app(self):
        app = pages.obtainium_app(CONFIG, CONFIG["apps"]["youtube"])
        link = pages.deep_link("app", app)
        self.assertNotRegex(link, r"[\s()\"|]")
        self.assertEqual(json.loads(unquote(link.split("obtainium://app/")[1])), app)

    def test_readme_lists_microg_before_the_apps(self):
        app = {"key": "a", "name": "App", "patches_name": "P", "patches": "o/p", "installed_package": "x.y", "needs_microg": True}
        text = pages.readme_apps({"repo": "o/r", "apps": {"a": app}}, {})
        self.assertLess(text.index("Download Morphe MicroG"), text.index("Add App to"))
        self.assertNotIn("| --- |", text)
        self.assertLess(text.index("Add App to"), text.index("Download Obtainium"))  # optional, so it comes last

    def test_microg_download_works_on_every_phone(self):
        names = ["microg-8.0.0-icon-arm64-v8a.apk", "microg-8.0.0-noicon.apk", "microg-8.0.0.apk"]
        release = {"assets": [{"name": n, "browser_download_url": f"https://example.com/{n}"} for n in names]}
        with mock.patch.object(pages, "gh_json", return_value=release):
            self.assertEqual(pages.microg_download(), "https://example.com/microg-8.0.0.apk")
        with mock.patch.object(pages, "gh_json", side_effect=BuildError("down")):
            self.assertEqual(pages.microg_download(), pages.MICROG_PAGE)

    def test_microg_filter_picks_one_file_per_processor(self):
        settings = json.loads(pages.microg_app()["additionalSettings"])
        names = ["microg-8.0.0-icon-arm64-v8a.apk", "microg-8.0.0-icon-armeabi-v7a.apk", "microg-8.0.0-noicon-arm64-v8a.apk",
                 "microg-8.0.0-noicon.apk", "microg-8.0.0.apk"]
        self.assertEqual([n for n in names if re.search(settings["apkFilterRegEx"], n)], names[:2])

    def test_download_page_is_complete(self):
        now = {"version": "1.2.3", "patches": "1.0.0", "page": "https://example.com/p", "date": "2026-12-26",
               "files": {"arm64-v8a": ("https://example.com/a.apk", 5_000_000)}}
        page = pages.site(CONFIG, {"x": now})
        self.assertNotIn("{{", page)
        self.assertIn('href="https://example.com/a.apk"', page)
        for key in CONFIG["apps"]:
            self.assertIn(f'id="{key}"', page)
            self.assertTrue(pages.icon(key), f"docs/site/icons/{key}.svg is missing")
            for size in ("wide", "phone"):
                image = pages.ROOT / "docs" / "banner" / f"{key}-{size}.png"
                self.assertTrue(image.exists(), f"{image.name} is missing: run docs/banner/render.py")


if __name__ == "__main__":
    unittest.main()
