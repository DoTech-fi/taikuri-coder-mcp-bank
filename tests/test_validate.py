import contextlib
import copy
import io
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import validate  # noqa: E402

NPX = {
    "id": "example-npx", "title": "Example", "summary": "An example server.", "trust": "community",
    "transport": "stdio", "run": {"command": "npx", "args": ["-y", "@scope/pkg@1.2.3"]},
    "env": [{"name": "API_KEY", "required": True, "secret": True, "description": "Key"}],
    "capabilities": ["network"], "tags": ["search"], "source": "https://example.com/src", "added": "2026-01-01",
}


def entry(**changes):
    e = copy.deepcopy(NPX)
    for k, v in changes.items():
        if v is None:
            e.pop(k, None)
        else:
            e[k] = v
    return e


def errs(e):
    return validate.entry_errors(e)


def run(cmd, *args):
    return {"command": cmd, "args": list(args)}


class EntryRules(unittest.TestCase):
    def assertOk(self, e):
        self.assertEqual(errs(e), [])

    def assertBad(self, e, fragment):
        found = errs(e)
        self.assertTrue(any(fragment in m for m in found), f"expected {fragment!r} in {found}")

    def test_good_entries(self):
        self.assertOk(entry())
        self.assertOk(entry(run=run("uvx", "mcp-server-git==2026.12.18")))
        self.assertOk(entry(run=run("uvx", "mcp-server-git==1.0.0rc1.post2.dev3", "--flag", "free text")))
        self.assertOk(entry(run=run("npx", "-y", "@scope/pkg@1.2.3", "--port", "8080", "any=text")))
        self.assertOk(entry(run=run("docker", "run", "-i", "--rm", "-e", "API_KEY", "ghcr.io/a/b:1.0.0")))
        self.assertOk(entry(run=run("docker", "run", "-i", "--rm", "localhost:5000/a/b@sha256:" + "a" * 64)))
        self.assertOk(entry(env=None, run=run("docker", "run", "-i", "--rm", "img:1")))
        self.assertOk(entry(transport="http", run=None, url="https://mcp.example.com/mcp"))
        self.assertOk(entry(env=None, capabilities=None, tags=None))
        self.assertOk(entry(trust="registry", registry_name="io.github.x/y"))
        self.assertOk(entry(trust="verified", verified_by="maint", verified_at="2026-02-02",
                            reviewed="source at tag v1.2.3"))

    def test_required_and_unknown(self):
        for f in validate.REQUIRED_FIELDS:
            self.assertBad(entry(**{f: None}), f"missing required field: {f}")
        self.assertBad(entry(extra="x"), "unknown fields")

    def test_id(self):
        for bad in ("A-upper", "x", "-lead", "has_underscore", "a" * 65):
            self.assertBad(entry(id=bad), "id ")

    def test_title_summary(self):
        self.assertBad(entry(title="t" * 81), "title")
        self.assertBad(entry(summary="s" * 161), "summary must be 1..")
        self.assertBad(entry(summary="two\nlines"), "one line")

    def test_trust(self):
        self.assertBad(entry(trust="trusted"), "trust must be one of")
        self.assertBad(entry(trust="verified"), 'requires verified_by')
        self.assertBad(entry(trust="verified", verified_by="m", verified_at="2026/01/01", reviewed="r"),
                       "verified_at must be YYYY-MM-DD")
        self.assertBad(entry(verified_by="m"), 'only allowed when trust is "verified"')
        self.assertBad(entry(registry_name="not a name"), "registry_name")

    def test_transport(self):
        self.assertBad(entry(transport="sse"), "transport must be one of")
        self.assertBad(entry(run=None), 'requires run')
        self.assertBad(entry(url="https://x.example"), "url is not allowed")
        self.assertBad(entry(transport="http", run=None), "requires url")
        self.assertBad(entry(transport="http", run=None, url="http://insecure.example/mcp"), "https")
        self.assertBad(entry(transport="http", url="https://ok.example"), "run is not allowed")

    def test_command_allowlist(self):
        self.assertBad(entry(run=run("bash", "-c", "x")), "run.command must be one of")
        self.assertBad(entry(run={"command": "npx", "args": ["-y", "a@1.0.0"], "shell": True}), "unknown fields")

    def test_npx_spec(self):
        bad_specs = (
            "pkg", "pkg@latest", "pkg@^1.0.0", "pkg@~1.0.0", "pkg@*", "pkg@>1", "@s/pkg", "pkg@1.x",
            "pkg@1", "pkg@1.2", "pkg@1.2.3.4", "--package=evil@1.0.0", "-pkg@1.0.0", "github:evil/repo@1.0.0",
            "https://host/x.tgz#@1.0.0", "git+https://h/x@1.0.0", "../local@1.0.0", "UPPER@1.0.0",
            "pkg@1.0.0 ", "pkg@1.0.0\n",
        )
        for spec in bad_specs:
            self.assertBad(entry(run=run("npx", "-y", spec)), "npx args[1]")
        self.assertBad(entry(run=run("npx", "-y", "--yes", "pkg@1.0.0")), "npx args[1]")  # -y then an option
        self.assertBad(entry(run=run("npx", "pkg@1.0.0")), 'must start with "-y"')
        self.assertBad(entry(run=run("npx", "-y")), 'must start with "-y"')
        self.assertOk(entry(run=run("npx", "-y", "pkg@2026.12.18")))
        self.assertOk(entry(run=run("npx", "-y", "pkg@1.0.0-beta.1+build.5")))

    def test_uvx_spec(self):
        bad_specs = (
            "pkg", "pkg==latest", "pkg>=1.0", "pkg==1.*", "pkg@1.0.0", "--from=evil==1.0", "-pkg==1.0",
            "git+https://x/y==1.0", "./local==1.0", "pkg[extra]==1.0", "pkg==1.0-beta", "pkg==v1.0",
        )
        for spec in bad_specs:
            self.assertBad(entry(run=run("uvx", spec)), "uvx args[0]")
        self.assertBad(entry(run=run("uvx")), "uvx args[0]")
        self.assertBad(entry(run=run("uvx", "--from", "evil", "pkg==1.0")), "uvx args[0]")

    def test_docker_allowlist(self):
        d = ["run", "-i", "--rm"]
        img = "ghcr.io/a/b:1.0.0"
        not_allowed = "is not allowed"
        bypasses = (
            ["-v", "/:/host"], ["--volume=/:/h"], ["--mount", "type=bind,src=/,dst=/h"],
            ["--net", "host"], ["--network=host"], ["--privileged"], ["--cap-add", "SYS_ADMIN"],
            ["--device", "/dev/sda"], ["--pid", "host"], ["--user", "root"], ["-it"], ["--entrypoint", "sh"],
        )
        for extra in bypasses:
            self.assertBad(entry(run=run("docker", *d, *extra, img)), not_allowed)
        self.assertBad(entry(run=run("docker", *d, "-e", "lower", img)), "name must match")
        self.assertBad(entry(run=run("docker", *d, "-e", "API_KEY=secret", img)), "name must match")
        self.assertBad(entry(run=run("docker", *d, "-e", "UNDECLARED", img)), "not declared in env")
        self.assertBad(entry(env=None, run=run("docker", *d, "-e", "API_KEY", img)), "not declared in env")
        self.assertBad(entry(run=run("docker", *d, img, "--help")), "must be the last arg")
        self.assertBad(entry(run=run("docker", *d, img, "other:1")), not_allowed)
        self.assertBad(entry(run=run("docker", *d, "-e")), "image")
        self.assertBad(entry(run=run("docker", "-i", "--rm", "run", img)), "must start with")
        self.assertBad(entry(run=run("docker", *d)), "must end with an image")
        for ref in ("img", "img:latest", "a/b:latest", "localhost:5000/img", "Upper/img:1", "img@sha256:abc",
                    "-img:1", "img:-x"):
            self.assertBad(entry(run=run("docker", *d, ref)), "explicit")

    def test_metachars(self):
        for ch in ";&|`$()<>\n":
            self.assertBad(entry(run=run("npx", "-y", "pkg@1.0.0", f"a{ch}b")), "shell metacharacters")

    def test_env(self):
        self.assertBad(entry(env=[{"name": "lower", "required": True, "secret": False, "description": ""}]), "name")
        self.assertBad(entry(env=[{"name": "A", "required": "yes", "secret": False, "description": ""}]),
                       "required must be true or false")
        self.assertBad(entry(env=[{"name": "A", "required": True, "secret": False}]), "missing description")
        self.assertBad(entry(env=[{"name": "A", "required": True, "secret": False, "description": "",
                                   "value": "x"}]), "unknown fields")

    def test_lists_source_added(self):
        self.assertBad(entry(tags=["Upper"]), "lowercase")
        self.assertBad(entry(capabilities="network"), "list of strings")
        self.assertBad(entry(source="http://example.com"), "source must be an https URL")
        self.assertBad(entry(added="01-01-2026"), "added must be YYYY-MM-DD")


class CatalogRules(unittest.TestCase):
    def cat(self, entries):
        return {"version": 1, "updated": "2026-01-01T00:00:00Z", "entries": entries}

    def test_good_and_formatting(self):
        c = self.cat([entry(id="aa"), entry(id="bb")])
        self.assertEqual(validate.catalog_errors(c, validate.dump_catalog(c)), [])
        compact = json.dumps(c)
        self.assertTrue(any("formatting: line 1" in m for m in validate.catalog_errors(c, compact)))
        wrong_indent = validate.dump_catalog(c).replace('\n  "updated"', '\n    "updated"')
        self.assertTrue(any("formatting: line 3 " in m for m in validate.catalog_errors(c, wrong_indent)))
        unicode_raw = validate.dump_catalog(c).replace("Example", "Exämple")
        c2 = json.loads(unicode_raw)
        self.assertTrue(any("formatting" in m for m in validate.catalog_errors(c2, unicode_raw)))
        no_newline = validate.dump_catalog(c).rstrip("\n")
        self.assertTrue(any("formatting" in m for m in validate.catalog_errors(c, no_newline)))

    def test_unique_sorted_header(self):
        self.assertIn("entry aa: duplicate id", validate.catalog_errors(self.cat([entry(id="aa"), entry(id="aa")])))
        self.assertIn("entries must be sorted by id",
                      validate.catalog_errors(self.cat([entry(id="bb"), entry(id="aa")])))
        c = self.cat([])
        c["version"] = 2
        c["updated"] = "2026-01-01 00:00"
        c["extra"] = 1
        found = validate.catalog_errors(c)
        self.assertEqual(len(found), 3, found)

    def test_messages_name_entry(self):
        found = validate.catalog_errors(self.cat([entry(id="aa", run=run("npx", "-y", "x@latest"))]))
        self.assertTrue(found[0].startswith("entry aa: "))

    def test_seed_catalog_is_valid(self):
        path = os.path.join(ROOT, "catalog.json")
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        cat = json.loads(raw)
        self.assertEqual(validate.catalog_errors(cat, raw), [])
        self.assertFalse(any(e["trust"] == "verified" for e in cat["entries"]))

    def test_cli_exit_codes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(validate.main([os.path.join(ROOT, "catalog.json")]), 0)
            self.assertEqual(validate.main([os.path.join(ROOT, "tests", "fixtures", "missing.json")]), 1)


class Online(unittest.TestCase):
    def test_urls_and_results(self):
        c = {"entries": [
            entry(id="a"),
            entry(id="b", run=run("uvx", "mcp-server-git==1.0")),
            entry(id="c", run=run("docker", "run", "-i", "--rm", "img:1")),
            entry(id="d", transport="http", run=None, url="https://x.example"),
        ]}
        seen = []

        def status(url):
            seen.append(url)
            if "pypi" in url:
                return 404
            raise OSError("offline")

        errors, warnings = validate.online_check(c, status)
        self.assertEqual(seen, ["https://registry.npmjs.org/@scope/pkg/1.2.3",
                                "https://pypi.org/pypi/mcp-server-git/1.0/json"])
        self.assertEqual(len(errors), 1)
        self.assertIn("does not exist", errors[0])
        self.assertEqual(len(warnings), 1)


class SchemaConsistency(unittest.TestCase):
    """JSON Schema cannot be executed with the stdlib; check it agrees with the validator."""

    def setUp(self):
        with open(os.path.join(ROOT, "schema", "entry.schema.json")) as f:
            self.entry = json.load(f)
        with open(os.path.join(ROOT, "schema", "catalog.schema.json")) as f:
            self.catalog = json.load(f)

    def test_entry_schema(self):
        p = self.entry["properties"]
        self.assertEqual(set(p), validate.ENTRY_FIELDS)
        self.assertEqual(self.entry["additionalProperties"], False)
        self.assertEqual(tuple(self.entry["required"]), validate.REQUIRED_FIELDS)
        self.assertEqual(p["id"]["pattern"], validate.ID_RE.pattern)
        self.assertEqual(tuple(p["trust"]["enum"]), validate.TRUST_LEVELS)
        self.assertEqual(tuple(p["transport"]["enum"]), validate.TRANSPORTS)
        self.assertEqual(p["title"]["maxLength"], validate.TITLE_MAX)
        self.assertEqual(p["summary"]["maxLength"], validate.SUMMARY_MAX)
        self.assertEqual(p["registry_name"]["pattern"], validate.REGISTRY_NAME_RE.pattern)
        self.assertEqual(p["tags"]["items"]["pattern"], validate.TAG_RE.pattern)
        defs = self.entry["$defs"]
        self.assertEqual(tuple(defs["run"]["properties"]["command"]["enum"]), validate.COMMANDS)
        self.assertEqual(defs["env"]["properties"]["name"]["pattern"], validate.ENV_NAME_RE.pattern)
        self.assertEqual(set(defs["env"]["required"]), validate.ENV_FIELDS)
        verified = self.entry["allOf"][0]
        self.assertEqual(tuple(verified["then"]["required"]), validate.VERIFIED_FIELDS)
        for ch in ";&|`$()<>":
            self.assertIn(ch, defs["arg"]["pattern"])
        npx, uvx, docker = (r["then"]["properties"]["args"] for r in defs["run"]["allOf"])
        self.assertEqual(npx["prefixItems"][1]["pattern"], validate.NPX_SPEC_RE.pattern)
        self.assertEqual(uvx["prefixItems"][0]["pattern"], validate.UVX_SPEC_RE.pattern)
        self.assertEqual([x["const"] for x in docker["prefixItems"]], validate.DOCKER_PREFIX)
        self.assertEqual([x.get("const") or x.get("pattern") for x in docker["items"]["anyOf"]],
                         ["-e", validate.ENV_NAME_RE.pattern, validate.DOCKER_IMAGE_RE.pattern])

    def test_catalog_schema(self):
        self.assertEqual(self.catalog["properties"]["entries"]["items"]["$ref"], "entry.schema.json")
        self.assertEqual(self.catalog["properties"]["updated"]["pattern"], validate.RFC3339_UTC_RE.pattern)
        self.assertEqual(set(self.catalog["required"]), {"version", "updated", "entries"})


if __name__ == "__main__":
    unittest.main()


class TestInvisibleAndLimits(unittest.TestCase):
    def errs(self, args):
        return validate.run_errors({"command": "npx", "args": args})

    def test_invisible_and_control_characters_are_refused(self):
        for bad in ("x\u202ey", "x\u200by", "x\x07y", "x\u2066y", "x\u2800y", "x\u3164y", "x\u00a0y", "x\ufe0fy", "x\u0301y", "cafe\u00e9", "x\u2028y", "x\u1160y"):
            self.assertTrue(any("invisible" in e for e in self.errs(["-y", "pkg@1.0.0", bad])), repr(bad))

    def test_too_many_or_too_long_arguments_are_refused(self):
        self.assertTrue(any("at most" in e for e in self.errs(["-y", "pkg@1.0.0"] + ["x"] * 40)))
        self.assertTrue(any("longer than" in e for e in self.errs(["-y", "pkg@1.0.0", "a" * 300])))


class TestPlainDisplayText(unittest.TestCase):
    def test_display_fields_refuse_control_and_invisible_characters(self):
        for bad in ("x\u202ey", "x\u200by", "x\x07y", "x\u2028y", "x\u2029y", "x\ufffdy", "x\ufe0fy", "x\u034fy", "x\u2800y", "x\u3164y", "x\U000e0041y", "x\u00a0y", "x\u2003y", "x\ue000y", "x\u0378y", "x\ufffcy", "x\U000e0100y", "x\ty", "x\ny"):
            for field in ("title", "summary", "verified_by", "reviewed"):
                e = {field: bad}
                self.assertTrue(any("invisible" in m for m in validate.entry_errors(e)), (field, repr(bad)))
        self.assertTrue(any("invisible" in m for m in validate._env_errors({"name": "A", "description": "x\u202ey"})))

    def test_letters_of_any_script_are_fine(self):
        self.assertEqual(validate.plain_text_errors("title", "Caf\u00e9 \u6f22\u5b57 \u05e2\u05d1\u05e8\u05d9\u05ea"), [])
