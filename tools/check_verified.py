#!/usr/bin/env python3
"""Fail when a PR makes an entry "verified" (or edits a verified entry) and the
PR author is not a maintainer.

Usage: python3 tools/check_verified.py BASE_CATALOG HEAD_CATALOG MAINTAINERS_FILE AUTHOR

BASE_CATALOG and MAINTAINERS_FILE must come from the base branch, so a PR cannot
add its own author to the maintainers list. A missing base catalog counts as empty.
"""
import json
import os
import sys


def read_maintainers(path):
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        lines = (ln.split("#", 1)[0].strip() for ln in f)
        return {ln.lstrip("@").lower() for ln in lines if ln}


def _entries(path):
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {e.get("id"): e for e in data.get("entries", []) if isinstance(e, dict)}


def promotions(base_path, head_path):
    """Ids that are "verified" in head and were not verified in base, are new, or changed."""
    base, head = _entries(base_path), _entries(head_path)
    return sorted(i for i, e in head.items() if e.get("trust") == "verified" and base.get(i) != e)


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    base, head, maintainers_file, author = argv
    promoted = promotions(base, head)
    if not promoted:
        print("OK: no entry was promoted to verified and no verified entry changed")
        return 0
    if author.lstrip("@").lower() in read_maintainers(maintainers_file):
        print(f"OK: {author} is a maintainer; promoted: {', '.join(promoted)}")
        return 0
    print(f"ERROR: {author} is not listed in .github/MAINTAINERS but this change "
          f"sets or changes trust \"verified\" entries: {', '.join(promoted)}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
