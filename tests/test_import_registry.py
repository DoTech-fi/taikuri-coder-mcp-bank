"""Importer mapping tests. Fixtures are real responses saved from
https://registry.modelcontextprotocol.io/v0 (no network is used here)."""
import contextlib
import copy
import io
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import import_registry as imp  # noqa: E402
import validate  # noqa: E402

TODAY = "2026-12-24"


def fixture(name):
    with open(os.path.join(FIX, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def convert(name):
    return imp.convert(fixture(name), TODAY)


class Mapping(unittest.TestCase):
    def assertValid(self, e):
        self.assertEqual(validate.entry_errors(e), [])
        self.assertEqual(e["trust"], "registry")

    def test_npm(self):
        e, _ = convert("server_npm_playwright")
        self.assertValid(e)
        self.assertEqual(e["id"], "microsoft-playwright-mcp")
        self.assertEqual(e["registry_name"], "io.github.microsoft/playwright-mcp")
        self.assertEqual(e["run"]["command"], "npx")
        self.assertEqual(e["run"]["args"][0], "-y")
        self.assertTrue(e["run"]["args"][1].startswith("@playwright/mcp@"))
        self.assertEqual(e["added"], TODAY)

    def test_npm_env_secret(self):
        e, _ = convert("server_npm_brave")
        self.assertValid(e)
        self.assertEqual(e["env"], [{"name": "BRAVE_API_KEY", "required": True, "secret": True,
                                     "description": "Your API key for the service"}])
        self.assertEqual(e["title"], "io.github.brave/brave-search-mcp-server")  # registry title is null

    def test_required_user_argument_is_reported(self):
        e, notes = convert("server_npm_filesystem")
        self.assertValid(e)
        self.assertEqual(len(e["run"]["args"]), 2)
        self.assertTrue(any("allowed_directory" in n for n in notes))

    def test_pypi(self):
        e, _ = convert("server_pypi_git")
        self.assertValid(e)
        self.assertEqual(e["run"]["command"], "uvx")
        self.assertRegex(e["run"]["args"][0], r"^mcp-server-git==\d")

    def test_oci_runtime_env(self):
        e, notes = convert("server_oci_github")
        self.assertValid(e)
        args = e["run"]["args"]
        self.assertEqual(args[:3], ["run", "-i", "--rm"])
        self.assertEqual(args[3:5], ["-e", "GITHUB_PERSONAL_ACCESS_TOKEN"])
        self.assertTrue(args[-1].startswith("ghcr.io/github/github-mcp-server:"))
        self.assertEqual(e["env"][0]["name"], "GITHUB_PERSONAL_ACCESS_TOKEN")
        self.assertTrue(e["env"][0]["secret"])
        self.assertFalse(any("=" in a for a in args))  # no values, no templates
        self.assertTrue(any("-p" in n for n in notes))

    def test_oci_terraform(self):
        e, _ = convert("server_oci_terraform")
        self.assertValid(e)
        self.assertEqual([v["name"] for v in e["env"]], ["TFE_ADDRESS", "TFE_TOKEN", "ENABLE_TF_OPERATIONS"])
        self.assertEqual([v["secret"] for v in e["env"]], [False, True, False])

    def test_oci_latest_tag_rejected(self):
        rec = fixture("server_oci_latest_redis")
        oci = next(p for p in rec["server"]["packages"] if p["registryType"] == "oci")
        with self.assertRaises(imp.Skip):
            imp.map_package(oci, [])
        # pypi is preferred over oci anyway; this record still has no https source
        with self.assertRaisesRegex(imp.Skip, "source"):
            imp.convert(rec, TODAY)

    def test_redis_with_source_falls_back_to_pypi(self):
        rec = fixture("server_oci_latest_redis")
        rec["server"]["repository"] = {"url": "https://github.com/redis/mcp-redis", "source": "github"}
        rec["server"]["packages"].reverse()  # oci first in the record must not matter
        e, _ = imp.convert(rec, TODAY)
        self.assertEqual(e["run"]["command"], "uvx")

    def test_unpinned_npm_rejected(self):
        rec = fixture("server_npm_playwright")
        rec["server"]["packages"][0]["version"] = "^1.0.0"
        with self.assertRaisesRegex(imp.Skip, "not pinned"):
            imp.convert(rec, TODAY)

    def test_mcpb_only_skipped(self):
        with self.assertRaisesRegex(imp.Skip, "unknown package type 'mcpb'"):
            convert("server_mcpb_only")

    def test_bad_env_name_skipped(self):
        with self.assertRaisesRegex(imp.Skip, "motherduck_token"):
            convert("server_bad_env_motherduck")

    def test_remote_streamable_http_preferred_over_sse(self):
        rec = fixture("server_remote_notion")
        rec["server"]["websiteUrl"] = "https://developers.notion.com"
        e, _ = imp.convert(rec, TODAY)
        self.assertValid(e)
        self.assertEqual(e["transport"], "http")
        self.assertEqual(e["url"], "https://mcp.notion.com/mcp")
        self.assertNotIn("run", e)

    def test_sse_used_when_only_option(self):
        rec = fixture("server_remote_notion")
        rec["server"]["websiteUrl"] = "https://developers.notion.com"
        rec["server"]["remotes"] = [r for r in rec["server"]["remotes"] if r["type"] == "sse"]
        e, _ = imp.convert(rec, TODAY)
        self.assertEqual(e["url"], "https://mcp.notion.com/sse")

    def test_remote_without_source_skipped(self):
        with self.assertRaisesRegex(imp.Skip, "source"):
            convert("server_remote_notion")

    def test_non_https_and_header_remotes_skipped(self):
        with self.assertRaisesRegex(imp.Skip, "not https"):
            imp.map_remote({"type": "streamable-http", "url": "http://x.example/mcp"})
        rec = fixture("server_oci_github")
        rec["server"]["packages"] = []
        with self.assertRaisesRegex(imp.Skip, "headers"):
            imp.convert(rec, TODAY)

    def test_templated_remote_and_non_latest(self):
        servers = fixture("list_playwright_cloud")["servers"]
        old = next(s for s in servers if not s["_meta"][imp.OFFICIAL]["isLatest"])
        new = next(s for s in servers if s["_meta"][imp.OFFICIAL]["isLatest"])
        with self.assertRaisesRegex(imp.Skip, "not the latest"):
            imp.convert(old, TODAY)
        with self.assertRaisesRegex(imp.Skip, "URL template"):
            imp.convert(new, TODAY)

    def test_inactive_skipped(self):
        rec = fixture("server_pypi_git")
        rec["_meta"][imp.OFFICIAL]["status"] = "deprecated"
        with self.assertRaisesRegex(imp.Skip, "not active"):
            imp.convert(rec, TODAY)


class Ids(unittest.TestCase):
    def test_rule(self):
        self.assertEqual(imp.make_id("io.github.ChromeDevTools/chrome-devtools-mcp"),
                         "chromedevtools-chrome-devtools-mcp")
        self.assertEqual(imp.make_id("com.stripe/mcp"), "com-stripe-mcp")
        long_id = imp.make_id("ai.example/" + "a-" * 60)
        self.assertLessEqual(len(long_id), 64)
        self.assertFalse(long_id.endswith("-"))
        self.assertTrue(validate.ID_RE.match(long_id))


class Merge(unittest.TestCase):
    def setUp(self):
        self.entry, _ = convert("server_npm_playwright")

    def test_add_then_update_keeps_id_added_and_curation(self):
        cat = {"version": 1, "updated": "", "entries": []}
        self.assertEqual(imp.merge(cat, copy.deepcopy(self.entry)), "added")
        cat["entries"][0].update(id="playwright", added="2026-01-01", capabilities=["browser"])
        self.assertEqual(imp.merge(cat, copy.deepcopy(self.entry)), "unchanged")
        newer = copy.deepcopy(self.entry)
        newer["run"]["args"][1] = "@playwright/mcp@9.9.9"
        self.assertEqual(imp.merge(cat, newer), "updated")
        e = cat["entries"][0]
        self.assertEqual((e["id"], e["added"], e["capabilities"]), ("playwright", "2026-01-01", ["browser"]))
        self.assertEqual(e["run"]["args"][1], "@playwright/mcp@9.9.9")

    def test_never_touches_verified_or_community(self):
        for trust in ("verified", "community"):
            other = dict(self.entry, trust=trust)
            cat = {"entries": [other]}
            with self.assertRaises(imp.Skip):
                imp.merge(cat, copy.deepcopy(self.entry))
            self.assertEqual(cat["entries"], [other])

    def test_id_collision(self):
        cat = {"entries": [dict(self.entry, registry_name="io.github.other/thing", trust="community")]}
        with self.assertRaisesRegex(imp.Skip, "id collision"):
            imp.merge(cat, copy.deepcopy(self.entry))


class Paging(unittest.TestCase):
    def test_cursor_paging_and_query(self):
        pages = {
            None: {"servers": [{"n": 1}], "metadata": {"nextCursor": "c1", "count": 1}},
            "c1": {"servers": [{"n": 2}], "metadata": {"count": 1}},
        }
        urls = []

        def get(url):
            urls.append(url)
            cursor = url.split("cursor=")[1].split("&")[0] if "cursor=" in url else None
            return pages[cursor]

        self.assertEqual([r["n"] for r in imp.iter_servers("fetch", get=get)], [1, 2])
        self.assertIn("version=latest", urls[0])
        self.assertIn("search=fetch", urls[0])
        self.assertIn("limit=100", urls[0])

    def test_fetch_by_name_url(self):
        seen = []
        imp.fetch_by_name("io.github.x/y", get=lambda u: seen.append(u) or {})
        self.assertEqual(seen, ["https://registry.modelcontextprotocol.io/v0/servers/io.github.x%2Fy/versions/latest"])


class CheckVerified(unittest.TestCase):
    def test_promotion_gate(self):
        import tempfile
        import check_verified as cv
        base = {"version": 1, "updated": "x", "entries": [{"id": "a", "trust": "registry"},
                                                          {"id": "b", "trust": "verified"}]}
        head = {"version": 1, "updated": "x", "entries": [{"id": "a", "trust": "verified"},
                                                          {"id": "b", "trust": "verified"},
                                                          {"id": "c", "trust": "verified"}]}
        with tempfile.TemporaryDirectory() as d:
            bp, hp, mp = (os.path.join(d, n) for n in ("base.json", "head.json", "MAINTAINERS"))
            for path, data in ((bp, base), (hp, head)):
                with open(path, "w") as f:
                    json.dump(data, f)
            with open(mp, "w") as f:
                f.write("# one GitHub login per line\nalice\n")
            self.assertEqual(cv.promotions(bp, hp), ["a", "c"])
            edited = {"entries": [{"id": "b", "trust": "verified", "run": "changed"}]}
            ep = os.path.join(d, "edited.json")
            with open(ep, "w") as f:
                json.dump(edited, f)
            self.assertEqual(cv.promotions(bp, ep), ["b"])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cv.main([bp, hp, mp, "mallory"]), 1)
                self.assertEqual(cv.main([bp, hp, mp, "Alice"]), 0)
                self.assertEqual(cv.main([bp, bp, mp, "mallory"]), 0)
                self.assertEqual(cv.main([os.path.join(d, "none.json"), hp, mp, "mallory"]), 1)


if __name__ == "__main__":
    unittest.main()
