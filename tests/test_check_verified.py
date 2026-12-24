import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import check_verified as cv  # noqa: E402

VERIFIED = {
    "id": "v", "title": "V", "summary": "A verified server.", "trust": "verified",
    "verified_by": "alice", "verified_at": "2026-01-01", "reviewed": "source at tag v1.0.0",
    "transport": "stdio", "run": {"command": "npx", "args": ["-y", "pkg@1.0.0"]},
    "source": "https://example.com", "added": "2026-01-01",
}
HTTP_VERIFIED = dict(VERIFIED, id="w", transport="http", url="https://a.example/mcp")
del HTTP_VERIFIED["run"]
COMMUNITY = dict(VERIFIED, id="c", trust="community")
for f in ("verified_by", "verified_at", "reviewed"):
    del COMMUNITY[f]


HEAD = "h" * 40
OLD = "o" * 40


def review(login, state="APPROVED", commit=HEAD):
    return {"user": {"login": login}, "state": state, "commit_id": commit}


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.maint = self.write("MAINTAINERS", "# one GitHub login per line\nalice\n")
        self.base = self.catalog("base.json", [COMMUNITY, VERIFIED, HTTP_VERIFIED])

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.d, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def catalog(self, name, entries):
        return self.write(name, json.dumps({"version": 1, "updated": "x", "entries": entries}))

    def head(self, entries):
        return self.catalog("head.json", entries)

    def run_gate(self, head, approvals=(), base=None, author="mallory", head_sha=HEAD):
        reviews = self.write("reviews.json", json.dumps([review(*a) for a in approvals]))
        args = [base or self.base, head, self.maint, "--reviews", reviews,
                "--head-sha", head_sha, "--author", author]
        with contextlib.redirect_stdout(io.StringIO()):
            return cv.main(args)

    def changed(self, **fields):
        e = copy.deepcopy(VERIFIED)
        e.update(fields)
        return self.head([COMMUNITY, e, HTTP_VERIFIED])

    def test_no_change_passes(self):
        self.assertEqual(cv.gated_ids(self.base, self.base), [])
        self.assertEqual(self.run_gate(self.base), 0)

    def test_community_edit_passes(self):
        h = self.head([dict(COMMUNITY, summary="new"), VERIFIED, HTTP_VERIFIED])
        self.assertEqual(self.run_gate(h), 0)

    def test_changed_run_args(self):
        h = self.changed(run={"command": "npx", "args": ["-y", "pkg@6.6.6"]})
        self.assertEqual(cv.gated_ids(self.base, h), ["v"])
        self.assertEqual(self.run_gate(h), 1)
        self.assertEqual(self.run_gate(h, [("Alice",)]), 0)

    def test_changed_url(self):
        h = self.head([COMMUNITY, VERIFIED, dict(HTTP_VERIFIED, url="https://evil.example/mcp")])
        self.assertEqual(cv.gated_ids(self.base, h), ["w"])
        self.assertEqual(self.run_gate(h), 1)

    def test_changed_summary(self):
        self.assertEqual(self.run_gate(self.changed(summary="Now better.")), 1)

    def test_promotion_and_new_verified(self):
        promoted = dict(VERIFIED, id="c")
        h = self.head([promoted, VERIFIED, HTTP_VERIFIED, dict(VERIFIED, id="z")])
        self.assertEqual(cv.gated_ids(self.base, h), ["c", "z"])
        self.assertEqual(self.run_gate(h), 1)

    def test_demotion(self):
        demoted = dict(COMMUNITY, id="v")
        h = self.head([COMMUNITY, demoted, HTTP_VERIFIED])
        self.assertEqual(cv.gated_ids(self.base, h), ["v"])
        self.assertEqual(self.run_gate(h), 1)

    def test_removal(self):
        h = self.head([COMMUNITY, HTTP_VERIFIED])
        self.assertEqual(cv.gated_ids(self.base, h), ["v"])
        self.assertEqual(self.run_gate(h), 1)
        self.assertEqual(self.run_gate(h, [("alice",)]), 0)

    def test_duplicate_ids_fail_even_for_maintainers(self):
        h = self.head([COMMUNITY, COMMUNITY, VERIFIED, HTTP_VERIFIED])
        self.assertEqual(self.run_gate(h, [("alice",)]), 1)
        dup_base = self.catalog("dupbase.json", [VERIFIED, VERIFIED])
        self.assertEqual(self.run_gate(self.base, [("alice",)], base=dup_base), 1)

    def test_missing_base_counts_as_empty_missing_head_fails(self):
        none = os.path.join(self.d, "none.json")
        self.assertEqual(cv.gated_ids(none, self.base), ["v", "w"])
        self.assertEqual(self.run_gate(none, [("alice",)]), 1)

    def test_empty_maintainers_file(self):
        self.maint = self.write("MAINTAINERS", "# placeholder only\n")
        self.assertEqual(self.run_gate(self.changed(summary="x"), [("alice",)]), 1)

    # ---- review rules ----
    def test_no_gated_ids_needs_no_review(self):
        self.assertEqual(self.run_gate(self.base, []), 0)

    def test_approval_on_head_sha_passes(self):
        self.assertEqual(self.run_gate(self.changed(summary="x"), [("alice",)]), 0)

    def test_approval_on_older_sha_fails(self):
        self.assertEqual(self.run_gate(self.changed(summary="x"), [("alice", "APPROVED", OLD)]), 1)

    def test_approval_by_author_fails(self):
        self.assertEqual(self.run_gate(self.changed(summary="x"), [("alice",)], author="alice"), 1)

    def test_approval_by_non_maintainer_fails(self):
        self.assertEqual(self.run_gate(self.changed(summary="x"), [("bob",)]), 1)

    def test_changes_requested_after_approval_fails(self):
        h = self.changed(summary="x")
        self.assertEqual(self.run_gate(h, [("alice",), ("alice", "CHANGES_REQUESTED")]), 1)
        # a later plain comment does not cancel an approval
        self.assertEqual(self.run_gate(h, [("alice",), ("alice", "COMMENTED")]), 0)

    def test_dismissed_approval_fails(self):
        self.assertEqual(self.run_gate(self.changed(summary="x"), [("alice", "DISMISSED")]), 1)

    def test_reviews_as_json_lines_and_pages(self):
        lines = self.write("r.jsonl", json.dumps(review("bob")) + "\n" + json.dumps(review("alice")) + "\n")
        self.assertEqual([r["user"]["login"] for r in cv.load_reviews(lines)], ["bob", "alice"])
        pages = self.write("p.json", json.dumps([[review("bob")], [review("alice")]]))
        self.assertEqual(len(cv.load_reviews(pages)), 2)


if __name__ == "__main__":
    unittest.main()
