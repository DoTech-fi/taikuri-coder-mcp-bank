#!/usr/bin/env python3
"""Validate catalog.json against the taikuri-coder MCP bank contract.

Usage: python3 tools/validate.py [path] [--online]

Exit code 0 when valid, 1 when any error is found. Standard library only.
"""
import argparse
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

# ---- contract constants (tests check these against schema/*.json) ----
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
REGISTRY_NAME_RE = re.compile(r"^[A-Za-z0-9.-]+/[A-Za-z0-9._-]+$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9.+-]*$")
# Exact-match patterns (always used with fullmatch). Shared with schema/entry.schema.json.
NPX_SPEC_RE = re.compile(
    r"^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~][a-z0-9._~-]*"
    r"@[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
UVX_SPEC_RE = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"==[0-9]+(\.[0-9]+)*((a|b|rc)[0-9]+)?(\.post[0-9]+)?(\.dev[0-9]+)?$")
DOCKER_IMAGE_RE = re.compile(
    r"^[a-z0-9]+([._-][a-z0-9]+)*(:[0-9]+)?(/[a-z0-9]+([._-][a-z0-9]+)*)*"
    r"(:[A-Za-z0-9_][A-Za-z0-9._-]{0,127}|@sha256:[0-9a-f]{64})$")
DOCKER_PREFIX = ["run", "-i", "--rm"]
TRUST_LEVELS = ("verified", "registry", "community")
TRANSPORTS = ("stdio", "http")
COMMANDS = ("npx", "uvx", "docker")
METACHARS = set(";&|`$()<>\n")
TITLE_MAX = 80
SUMMARY_MAX = 160

ENTRY_FIELDS = {
    "id", "title", "summary", "trust", "verified_by", "verified_at", "reviewed",
    "registry_name", "transport", "run", "url", "env", "capabilities", "tags",
    "source", "added",
}
REQUIRED_FIELDS = ("id", "title", "summary", "trust", "transport", "source", "added")
VERIFIED_FIELDS = ("verified_by", "verified_at", "reviewed")
ENV_FIELDS = {"name", "required", "secret", "description"}

# Canonical key order used when writing entries (importer and formatter).
KEY_ORDER = [
    "id", "title", "summary", "trust", "verified_by", "verified_at", "reviewed",
    "registry_name", "transport", "run", "url", "env", "capabilities", "tags",
    "source", "added",
]


def dump_catalog(catalog):
    """The one canonical serialisation of a catalog (2-space indent + newline)."""
    return json.dumps(catalog, indent=2) + "\n"


def order_entry(entry):
    known = [k for k in KEY_ORDER if k in entry]
    rest = [k for k in entry if k not in KEY_ORDER]
    return {k: entry[k] for k in known + rest}


# ---- version / package helpers ----
def is_pinned_version(v):
    """An exact version: starts with a digit, no ranges, no wildcards, not 'latest'."""
    if not isinstance(v, str) or not v or v.lower() == "latest":
        return False
    if not re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", v):
        return False
    return not any(part in ("x", "X", "*") for part in v.split("."))


def split_npm_spec(spec):
    """'@scope/pkg@1.2.3' -> ('@scope/pkg', '1.2.3'); split on the last '@'."""
    at = spec.rfind("@")
    if at <= 0:
        return spec, None
    return spec[:at], spec[at + 1:]


def split_pypi_spec(spec):
    """'pkg==1.2.3' -> ('pkg', '1.2.3')."""
    name, sep, ver = spec.partition("==")
    return (name, ver) if sep else (spec, None)


def docker_image_ok(ref):
    """Image must fully match DOCKER_IMAGE_RE (explicit tag or digest) and not be :latest."""
    return (isinstance(ref, str) and DOCKER_IMAGE_RE.fullmatch(ref) is not None
            and not ref.endswith(":latest"))


def _docker_errors(args, env_names):
    """Allowlist: run -i --rm, then ("-e", NAME) pairs, then exactly one image as the last arg."""
    if args[:3] != DOCKER_PREFIX:
        return ['docker args must start with "run", "-i", "--rm"']
    rest = args[3:]
    if not rest:
        return ["docker args must end with an image reference"]
    errs = []
    image, opts = rest[-1], rest[:-1]
    if not docker_image_ok(image):
        errs.append(f'docker image "{image}" must be a lowercase image reference with an explicit '
                    'non-latest tag or a sha256 digest, and must be the last arg')
    i = 0
    while i < len(opts):
        flag = opts[i]
        if flag != "-e":
            errs.append(f'docker option {flag!r} is not allowed (only "-e NAME" pairs before the image)')
            i += 1
            continue
        if i + 1 >= len(opts):
            errs.append('docker "-e" must be followed by an env name')
            break
        name = opts[i + 1]
        if not ENV_NAME_RE.fullmatch(name):
            errs.append(f'docker "-e {name}": name must match {ENV_NAME_RE.pattern} (no values)')
        elif env_names is not None and name not in env_names:
            errs.append(f'docker "-e {name}": {name} is not declared in env')
        i += 2
    return errs


MAX_ARGS = 32
MAX_ARG_LEN = 256


# Code points the terminal may not show as themselves, beyond the Unicode categories below. The ranges are the Go
# standard library's tables for Variation_Selector and Other_Default_Ignorable_Code_Point (the Go clients' rule).
_VARIATION_SELECTORS = ((0x180B, 0x180D), (0x180F, 0x180F), (0xFE00, 0xFE0F), (0xE0100, 0xE01EF))
_OTHER_DEFAULT_IGNORABLE = ((0x34F, 0x34F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x2065, 0x2065), (0x3164, 0x3164),
                            (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0xE0000, 0xE0FFF))
_ALSO_HIDDEN = (0x2800, 0xFFFC, 0xFFFD)


def is_hidden(ch):
    """True for a character a terminal may not show as itself (same rule as safetext.Hidden in the Go clients):
    anything that is not graphic (control, format, line/paragraph separator, unassigned, private use, surrogate),
    every space other than U+0020, variation selectors, other default-ignorable code points, and U+2800, U+FFFC,
    U+FFFD.

    Checked against the Go rule over every code point: the only differences are characters assigned in a newer Unicode
    version than the Go toolchain knows (Go then refuses them, Python accepts), so Python never refuses more than the
    clients do. The clients are the install-time gate."""
    cp = ord(ch)
    if ch == " ":
        return False
    if cp in _ALSO_HIDDEN:
        return True
    for lo, hi in _VARIATION_SELECTORS + _OTHER_DEFAULT_IGNORABLE:
        if lo <= cp <= hi:
            return True
    cat = unicodedata.category(ch)
    if cat == "Zs":
        return True
    return cat[0] not in "LMNPS"  # C* (control, format, surrogate, private use, unassigned) and Zl, Zp


def plain_text_errors(label, text):
    """Display text (title, summary, ...) may hold letters of any script but nothing a terminal may not show as
    itself (see is_hidden), no tab or newline (these are one-line fields), and no invalid text. Same rule as the Go
    clients (bank.PlainText)."""
    for ch in text:
        if ch in "\t\n" or is_hidden(ch):
            return [f"{label} contains a control, invisible or invalid character (U+{ord(ch):04X})"]
    return []


def run_errors(run, env_names=None):
    """Problems with a run object. env_names: names declared in the entry's env list."""
    if not isinstance(run, dict):
        return ["run must be an object"]
    errs = []
    extra = set(run) - {"command", "args"}
    if extra:
        errs.append(f"run has unknown fields: {sorted(extra)}")
    cmd, args = run.get("command"), run.get("args")
    if cmd not in COMMANDS:
        errs.append(f'run.command must be one of {list(COMMANDS)}, got {cmd!r}')
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return errs + ["run.args must be a list of strings"]
    if len(args) > MAX_ARGS:
        errs.append(f"run has {len(args)} args, at most {MAX_ARGS}")
    for a in args:
        bad = sorted(set(a) & METACHARS)
        if bad:
            errs.append(f"run arg {a!r} contains shell metacharacters {bad}")
        if len(a) > MAX_ARG_LEN:
            errs.append(f"a run argument is longer than {MAX_ARG_LEN} characters")
        if not re.fullmatch(r"[\x20-\x7e]*", a):
            errs.append(f"run arguments must be printable ASCII (no control, invisible or non-ASCII characters): {a!r}")
    if cmd == "npx":
        if len(args) < 2 or args[0] != "-y":
            errs.append('npx args must start with "-y", "<package>@<x.y.z>"')
        elif not NPX_SPEC_RE.fullmatch(args[1]):
            errs.append(f'npx args[1] "{args[1]}" must be "<npm package>@<exact x.y.z version>"')
    elif cmd == "uvx":
        if not args or not UVX_SPEC_RE.fullmatch(args[0]):
            got = args[0] if args else ""
            errs.append(f'uvx args[0] "{got}" must be "<pypi package>==<exact version>"')
    elif cmd == "docker":
        errs.extend(_docker_errors(args, env_names))
    return errs


def _is_https(u):
    if not isinstance(u, str):
        return False
    p = urllib.parse.urlparse(u)
    return p.scheme == "https" and bool(p.netloc) and not any(c.isspace() for c in u)


def _is_str_list(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def entry_errors(e):
    """Return a list of human readable problems for one entry."""
    if not isinstance(e, dict):
        return ["entry must be an object"]
    errs = []
    unknown = set(e) - ENTRY_FIELDS
    if unknown:
        errs.append(f"unknown fields: {sorted(unknown)}")
    for f in REQUIRED_FIELDS:
        if f not in e:
            errs.append(f"missing required field: {f}")
    for f in ENTRY_FIELDS - {"run", "env", "capabilities", "tags"}:
        if f in e and not isinstance(e[f], str):
            errs.append(f"{f} must be a string")
    if isinstance(e.get("id"), str) and not ID_RE.match(e["id"]):
        errs.append(f'id "{e["id"]}" must match {ID_RE.pattern}')
    if isinstance(e.get("title"), str) and (not e["title"].strip() or len(e["title"]) > TITLE_MAX):
        errs.append(f"title must be 1..{TITLE_MAX} characters")
    for f in ("title", "summary", "verified_by", "reviewed"):
        if isinstance(e.get(f), str):
            errs += plain_text_errors(f, e[f])
    s = e.get("summary")
    if isinstance(s, str):
        if not s.strip() or len(s) > SUMMARY_MAX:
            errs.append(f"summary must be 1..{SUMMARY_MAX} characters")
        if "\n" in s or "\r" in s:
            errs.append("summary must be one line")

    trust = e.get("trust")
    if "trust" in e and trust not in TRUST_LEVELS:
        errs.append(f"trust must be one of {list(TRUST_LEVELS)}, got {trust!r}")
    if trust == "verified":
        for f in VERIFIED_FIELDS:
            if not (isinstance(e.get(f), str) and e[f].strip()):
                errs.append(f'trust "verified" requires {f}')
        if isinstance(e.get("verified_at"), str) and not DATE_RE.match(e["verified_at"]):
            errs.append("verified_at must be YYYY-MM-DD")
    else:
        for f in VERIFIED_FIELDS:
            if f in e:
                errs.append(f'{f} is only allowed when trust is "verified"')
    if isinstance(e.get("registry_name"), str) and not REGISTRY_NAME_RE.match(e["registry_name"]):
        errs.append("registry_name must look like a reverse-DNS registry name (e.g. io.github.x/y)")

    transport = e.get("transport")
    if "transport" in e and transport not in TRANSPORTS:
        errs.append(f"transport must be one of {list(TRANSPORTS)}, got {transport!r}")
    if transport == "stdio":
        if "run" not in e:
            errs.append('transport "stdio" requires run')
        else:
            env_names = None
            if isinstance(e.get("env"), list):
                env_names = {v.get("name") for v in e["env"] if isinstance(v, dict)}
            errs.extend(run_errors(e["run"], env_names if env_names is not None else set()))
        if "url" in e:
            errs.append('url is not allowed when transport is "stdio"')
    if transport == "http":
        if "url" not in e:
            errs.append('transport "http" requires url')
        elif not _is_https(e["url"]):
            errs.append(f'url "{e["url"]}" must be an https URL')
        if "run" in e:
            errs.append('run is not allowed when transport is "http"')

    if "env" in e:
        if not isinstance(e["env"], list):
            errs.append("env must be a list")
        else:
            for i, v in enumerate(e["env"]):
                errs.extend(f"env[{i}]: {m}" for m in _env_errors(v))
    for f in ("capabilities", "tags"):
        if f in e and not _is_str_list(e[f]):
            errs.append(f"{f} must be a list of strings")
    if _is_str_list(e.get("tags")):
        for t in e["tags"]:
            if not TAG_RE.match(t):
                errs.append(f'tag "{t}" must be lowercase ({TAG_RE.pattern})')
    if _is_str_list(e.get("capabilities")):
        for c in e["capabilities"]:
            if not TAG_RE.match(c) or len(c) > 32:
                errs.append(f'capability "{c}" must be a short lowercase string')

    if isinstance(e.get("source"), str) and not _is_https(e["source"]):
        errs.append("source must be an https URL")
    if isinstance(e.get("added"), str) and not DATE_RE.match(e["added"]):
        errs.append("added must be YYYY-MM-DD")
    return errs


def _env_errors(v):
    if not isinstance(v, dict):
        return ["must be an object"]
    errs = []
    extra = set(v) - ENV_FIELDS
    if extra:
        errs.append(f"unknown fields: {sorted(extra)}")
    for f in sorted(ENV_FIELDS):
        if f not in v:
            errs.append(f"missing {f}")
    if "name" in v and not (isinstance(v["name"], str) and ENV_NAME_RE.match(v["name"])):
        errs.append(f'name {v["name"]!r} must match {ENV_NAME_RE.pattern}')
    for f in ("required", "secret"):
        if f in v and not isinstance(v[f], bool):
            errs.append(f"{f} must be true or false")
    if "description" in v and not isinstance(v["description"], str):
        errs.append("description must be a string")
    elif isinstance(v.get("description"), str):
        errs += plain_text_errors("env description", v["description"])
    return errs


def catalog_errors(catalog, raw_text=None):
    """Validate a parsed catalog. raw_text enables the formatting check."""
    if not isinstance(catalog, dict):
        return ["catalog must be a JSON object"]
    errs = []
    extra = set(catalog) - {"version", "updated", "entries"}
    if extra:
        errs.append(f"catalog has unknown fields: {sorted(extra)}")
    if catalog.get("version") != 1 or isinstance(catalog.get("version"), bool):
        errs.append("version must be 1")
    if not (isinstance(catalog.get("updated"), str) and RFC3339_UTC_RE.match(catalog["updated"])):
        errs.append("updated must be an RFC3339 UTC timestamp like 2026-01-31T12:00:00Z")
    entries = catalog.get("entries")
    if not isinstance(entries, list):
        return errs + ["entries must be a list"]
    seen = set()
    ids = []
    for i, e in enumerate(entries):
        label = e.get("id") if isinstance(e, dict) and isinstance(e.get("id"), str) else f"#{i}"
        errs.extend(f"entry {label}: {m}" for m in entry_errors(e))
        if isinstance(e, dict) and isinstance(e.get("id"), str):
            if e["id"] in seen:
                errs.append(f"entry {label}: duplicate id")
            seen.add(e["id"])
            ids.append(e["id"])
    if ids != sorted(ids):
        errs.append("entries must be sorted by id")
    if raw_text is not None:
        fmt = format_error(raw_text, dump_catalog(catalog))
        if fmt:
            errs.append(fmt)
    return errs


def format_error(raw, expected):
    """None when raw equals the canonical text, else a message naming the first differing line."""
    if raw == expected:
        return None
    got_lines, want_lines = raw.split("\n"), expected.split("\n")
    for n, (g, w) in enumerate(zip(got_lines, want_lines), start=1):
        if g != w:
            return (f"formatting: line {n} differs from json.dumps(catalog, indent=2) + newline: "
                    f"got {g!r}, expected {w!r}")
    n = min(len(got_lines), len(want_lines)) + 1
    if not raw.endswith("\n"):
        return "formatting: file must end with exactly one trailing newline"
    return f"formatting: line {n}: file has extra or missing lines (expected {len(want_lines) - 1} lines)"


# ---- --online ----
def _http_status(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "taikuri-coder-mcp-bank-validator"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as ex:
        return ex.code


def package_urls(entry):
    """Yield (label, url) for packages that can be checked online. Docker is skipped."""
    run = entry.get("run") or {}
    args = run.get("args") or []
    if run.get("command") == "npx" and len(args) >= 2:
        name, ver = split_npm_spec(args[1])
        yield f"npm {name}@{ver}", f"https://registry.npmjs.org/{name}/{urllib.parse.quote(ver)}"
    elif run.get("command") == "uvx" and args:
        name, ver = split_pypi_spec(args[0])
        yield f"pypi {name}=={ver}", f"https://pypi.org/pypi/{name}/{urllib.parse.quote(ver)}/json"


def online_check(catalog, status_fn=_http_status):
    """Return (errors, warnings). 404 is an error; network trouble and 5xx are warnings."""
    errors, warnings = [], []
    for e in catalog.get("entries", []):
        for label, url in package_urls(e):
            try:
                code = status_fn(url)
            except Exception as ex:  # network failure
                warnings.append(f"entry {e.get('id')}: could not check {label}: {ex}")
                continue
            if code == 404:
                errors.append(f"entry {e.get('id')}: {label} does not exist")
            elif code != 200:
                warnings.append(f"entry {e.get('id')}: {label} check returned HTTP {code}")
    return errors, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", nargs="?", default="catalog.json")
    ap.add_argument("--online", action="store_true", help="also check npm/pypi package versions exist")
    a = ap.parse_args(argv)
    try:
        with open(a.path, encoding="utf-8") as f:
            raw = f.read()
        catalog = json.loads(raw)
    except (OSError, ValueError) as ex:
        print(f"ERROR: cannot read {a.path}: {ex}")
        return 1
    errors = catalog_errors(catalog, raw)
    warnings = []
    if a.online and isinstance(catalog, dict) and isinstance(catalog.get("entries"), list):
        oe, warnings = online_check(catalog)
        errors += oe
    for w in warnings:
        print(f"WARNING: {w}")
    for m in errors:
        print(f"ERROR: {m}")
    n = len(catalog.get("entries", [])) if isinstance(catalog, dict) else 0
    if errors:
        print(f"FAIL: {len(errors)} error(s) in {a.path}")
        return 1
    print(f"OK: {a.path} is valid ({n} entries{', online checked' if a.online else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
