#!/usr/bin/env python3
"""Maintainer gate for verified entries (run by CI from the base branch tip).

Usage:
  python3 tools/check_verified.py BASE_CATALOG HEAD_CATALOG MAINTAINERS_FILE \
      --reviews REVIEWS_JSON --head-sha SHA --author PR_AUTHOR

An id is gated when it is:
  * verified in HEAD and its HEAD entry differs in any field from the BASE entry
    (promotion, new verified entry, or any edit of a verified entry), or
  * verified in BASE and missing or different in HEAD (demotion, edit or removal).
Gated ids need an APPROVED review whose commit_id equals --head-sha, by a login in
MAINTAINERS_FILE who is not --author. Each reviewer's latest APPROVED, CHANGES_REQUESTED
or DISMISSED review counts (COMMENTED reviews do not change it).
REVIEWS_JSON is the GitHub "list reviews" response: a JSON array, an array of pages,
or JSON lines (one review per line, as `gh api --paginate --jq '.[]'` writes).
Duplicate ids in either catalog always fail. A missing BASE catalog counts as empty;
a missing or unreadable HEAD catalog fails.
"""
import argparse
import json
import os
import sys


class GateError(Exception):
    pass


def read_maintainers(path):
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        lines = (ln.split("#", 1)[0].strip() for ln in f)
        return {ln.lstrip("@").lower() for ln in lines if ln}


def _entries(path, label, missing_ok):
    if not path or not os.path.exists(path):
        if missing_ok:
            return {}
        raise GateError(f"{label} catalog {path!r} not found")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        items = data["entries"]
    except (ValueError, KeyError, TypeError) as ex:
        raise GateError(f"{label} catalog is not readable: {ex}")
    out = {}
    for e in items:
        if not isinstance(e, dict):
            raise GateError(f"{label} catalog has a non-object entry")
        i = e.get("id")
        if i in out:
            raise GateError(f"{label} catalog has duplicate id {i!r}")
        out[i] = e
    return out


def gated_ids(base_path, head_path):
    """Ids whose change needs a maintainer. Raises GateError on duplicates or bad input."""
    base = _entries(base_path, "base", missing_ok=True)
    head = _entries(head_path, "head", missing_ok=False)
    ids = set()
    for i, e in head.items():
        if e.get("trust") == "verified" and base.get(i) != e:
            ids.add(i)
    for i, e in base.items():
        if e.get("trust") == "verified" and head.get(i) != e:
            ids.add(i)
    return sorted(ids, key=str)


def load_reviews(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        data = json.loads(text) if text.strip() else []
    except ValueError:
        data = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    if isinstance(data, dict):
        data = [data]
    flat = []
    for item in data:
        flat.extend(item if isinstance(item, list) else [item])
    if not all(isinstance(r, dict) for r in flat):
        raise GateError("reviews file must contain review objects")
    return flat


def approving_maintainers(reviews, maintainers, head_sha, author):
    """Maintainers (not the author) whose latest decisive review approves head_sha."""
    latest = {}
    for r in reviews:  # GitHub lists reviews in chronological order
        login = ((r.get("user") or {}).get("login") or "").lower()
        if login and r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login] = r
    author = author.lstrip("@").lower()
    return sorted(login for login, r in latest.items()
                  if r.get("state") == "APPROVED" and r.get("commit_id") == head_sha
                  and login in maintainers and login != author)


def main(argv):
    ap = argparse.ArgumentParser(description="Maintainer gate for verified entries.")
    ap.add_argument("base")
    ap.add_argument("head")
    ap.add_argument("maintainers")
    ap.add_argument("--reviews", required=True)
    ap.add_argument("--head-sha", required=True)
    ap.add_argument("--author", required=True)
    a = ap.parse_args(argv)
    try:
        ids = gated_ids(a.base, a.head)
        if not ids:
            print("OK: no verified entry was added, changed or removed")
            return 0
        approvers = approving_maintainers(load_reviews(a.reviews), read_maintainers(a.maintainers),
                                          a.head_sha, a.author)
    except (GateError, OSError, ValueError) as ex:
        print(f"ERROR: {ex}")
        return 1
    listed = ", ".join(map(str, ids))
    if approvers:
        print(f"OK: verified changes ({listed}) approved on {a.head_sha} by {', '.join(approvers)}")
        return 0
    print(f"ERROR: verified changes ({listed}) need an approving review on head {a.head_sha} "
          "by a maintainer listed in .github/MAINTAINERS who is not the PR author")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
