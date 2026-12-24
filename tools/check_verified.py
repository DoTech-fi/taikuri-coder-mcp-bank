#!/usr/bin/env python3
"""Maintainer gate for verified entries (run by CI from the BASE branch).

Usage: python3 tools/check_verified.py BASE_CATALOG HEAD_CATALOG MAINTAINERS_FILE AUTHOR

A maintainer author is required when an id is:
  * verified in HEAD and its HEAD entry differs in any field from the BASE entry
    (promotion, new verified entry, or any edit of a verified entry), or
  * verified in BASE and missing or different in HEAD (demotion, edit or removal).
Duplicate ids in either catalog always fail. A missing BASE catalog counts as empty;
a missing or unreadable HEAD catalog fails.
"""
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


# kept for readability in callers/tests
promotions = gated_ids


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    base, head, maintainers_file, author = argv
    try:
        ids = gated_ids(base, head)
    except GateError as ex:
        print(f"ERROR: {ex}")
        return 1
    if not ids:
        print("OK: no verified entry was added, changed or removed")
        return 0
    if author.lstrip("@").lower() in read_maintainers(maintainers_file):
        print(f"OK: {author} is a maintainer; verified changes: {', '.join(map(str, ids))}")
        return 0
    print(f"ERROR: {author} is not listed in .github/MAINTAINERS (base branch) but this change "
          f"adds, changes or removes verified entries: {', '.join(map(str, ids))}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
