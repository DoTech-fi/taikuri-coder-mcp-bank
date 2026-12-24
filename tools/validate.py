#!/usr/bin/env python3
"""Validate catalog.json against the taikuri-coder MCP bank contract.

Usage: python3 tools/validate.py [path] [--online]

Exit code 0 when valid, 1 when any error is found. Standard library only.
"""
import argparse
import json
import re
import sys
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
NPM_NAME_RE = re.compile(r"^(@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$")
NPM_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
PYPI_NAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")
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
    if not re.match(r"^[0-9][0-9A-Za-z.+-]*$", v):
        return False
    return not any(part in ("x", "X", "*") for part in v.split("."))


def split_npm_spec(spec):
    """'@scope/pkg@1.2.3' -> ('@scope/pkg', '1.2.3'); split on the last '@'."""
    at = spec.rfind("@")
    if at <= 0:
        return spec, None
    return spec[:at], spec[at + 1:]


def split_pypi_spec(spec):
    """'pkg==1.2.3' or 'pkg@1.2.3' -> ('pkg', '1.2.3')."""
    if "==" in spec:
        name, _, ver = spec.partition("==")
        return name, ver
    if "@" in spec:
        name, _, ver = spec.partition("@")
        return name, ver
    return spec, None


def docker_image_ok(ref):
    """Image needs an explicit non-latest tag or a sha256 digest."""
    if "@" in ref:
        name, _, digest = ref.partition("@")
        return bool(name) and re.match(r"^sha256:[a-f0-9]{64}$", digest) is not None
    last = ref.rsplit("/", 1)[-1]
    if ":" not in last:
        return False
    tag = last.rsplit(":", 1)[1]
    return bool(tag) and tag != "latest" and re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$", tag) is not None


def _docker_errors(args):
    errs = []
    if args[:3] != ["run", "-i", "--rm"]:
        errs.append('docker args must start with "run", "-i", "--rm"')
    if len(args) < 4 or args[-1].startswith("-"):
        errs.append("docker args must end with an image reference")
    elif not docker_image_ok(args[-1]):
        errs.append(f'docker image "{args[-1]}" must have an explicit non-latest tag or a digest')
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a == "--privileged" or a.startswith("--privileged="):
            errs.append("docker --privileged is not allowed")
        if a in ("--network", "--net") and nxt == "host" or a in ("--network=host", "--net=host"):
            errs.append("docker host networking is not allowed")
        vol = None
        if a in ("-v", "--volume"):
            vol = nxt
        elif a.startswith("--volume="):
            vol = a.split("=", 1)[1]
        elif a.startswith("-v") and len(a) > 2:
            vol = a[2:]
        if vol is not None and (vol == "/" or vol.startswith("/:")):
            errs.append('docker bind mount of "/" is not allowed')
        if a == "--mount" and re.search(r"(^|,)(source|src)=/(,|$)", nxt):
            errs.append('docker bind mount of "/" is not allowed')
    return errs


def run_errors(run):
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
    for a in args:
        bad = sorted(set(a) & METACHARS)
        if bad:
            errs.append(f"run arg {a!r} contains shell metacharacters {bad}")
    if cmd == "npx":
        if len(args) < 2 or args[0] != "-y":
            errs.append('npx args must start with "-y", "<package>@<version>"')
        else:
            name, ver = split_npm_spec(args[1])
            if not NPM_NAME_RE.match(name):
                errs.append(f'npx package name in "{args[1]}" is not a valid npm package name')
            if not (is_pinned_version(ver) and NPM_VERSION_RE.match(ver)):
                errs.append(f'npx package "{args[1]}" must be pinned to an exact x.y.z version')
    elif cmd == "uvx":
        if not args:
            errs.append('uvx args[0] must be "<package>==<version>"')
        else:
            name, ver = split_pypi_spec(args[0])
            if not PYPI_NAME_RE.match(name):
                errs.append(f'uvx package name in "{args[0]}" is not a valid PyPI package name')
            if not is_pinned_version(ver):
                errs.append(f'uvx package "{args[0]}" must be pinned to an exact version')
    elif cmd == "docker":
        errs.extend(_docker_errors(args))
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
            errs.extend(run_errors(e["run"]))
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
    if raw_text is not None and raw_text != dump_catalog(catalog):
        errs.append("formatting: file must equal json.dumps(catalog, indent=2) plus a trailing newline")
    return errs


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
