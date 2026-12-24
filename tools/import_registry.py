#!/usr/bin/env python3
"""Import servers from the official MCP Registry into catalog.json as trust "registry".

Examples:
  python3 tools/import_registry.py --name io.github.microsoft/playwright-mcp
  python3 tools/import_registry.py --search filesystem --limit 5 --dry-run
  python3 tools/import_registry.py --limit 50        # page through the whole registry

Rules (see README "Registry importer"):
  * only records with status "active" and isLatest true (queried with version=latest)
  * one way to run is chosen in this order: npm package, pypi package, oci package,
    streamable-http remote, sse remote (sse only when no streamable-http remote exists).
    The first candidate that satisfies the contract wins.
  * id = registry name with a leading "io.github." removed, lowercased, every run of
    characters outside [a-z0-9] replaced by "-", trimmed of "-", cut to 64 characters.
    Entries already in the catalog are matched by registry_name first, so ids stay stable.
  * never touches entries whose trust is "verified" or "community".
"""
import argparse
import datetime
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import validate  # noqa: E402

API = "https://registry.modelcontextprotocol.io/v0"
OFFICIAL = "io.modelcontextprotocol.registry/official"
PUBLISHER = "io.modelcontextprotocol.registry/publisher-provided"
ENV_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


class Skip(Exception):
    """Raised when a registry record cannot satisfy the contract."""


# ---- registry access ----
def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "taikuri-coder-mcp-bank-importer",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch_by_name(name, get=_get_json):
    return get(f"{API}/servers/{urllib.parse.quote(name, safe='')}/versions/latest")


def iter_servers(search=None, get=_get_json):
    """Yield records from GET /v0/servers?version=latest, following metadata.nextCursor."""
    params = {"limit": "100", "version": "latest"}
    if search:
        params["search"] = search
    cursor = None
    while True:
        q = dict(params, **({"cursor": cursor} if cursor else {}))
        page = get(f"{API}/servers?{urllib.parse.urlencode(q)}")
        yield from page.get("servers") or []
        cursor = (page.get("metadata") or {}).get("nextCursor")
        if not cursor:
            return


# ---- mapping ----
def make_id(registry_name):
    s = registry_name
    if s.startswith("io.github."):
        s = s[len("io.github."):]
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    s = s[:64].rstrip("-")
    if not validate.ID_RE.match(s):
        raise Skip(f"cannot derive a valid id from {registry_name!r}")
    return s


def one_line(text, limit):
    text = " ".join((text or "").split())
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text


def _env_item(name, description, required, secret):
    if not validate.ENV_NAME_RE.match(name):
        raise Skip(f"environment variable name {name!r} is not allowed by the contract")
    return {"name": name, "required": bool(required), "secret": bool(secret),
            "description": one_line(description, 300)}


def map_env(pkg):
    return [_env_item(v.get("name", ""), v.get("description"), v.get("isRequired"), v.get("isSecret"))
            for v in pkg.get("environmentVariables") or []]


def _fixed_args(arguments, notes):
    """Fixed-value package arguments become run args; user-input arguments are reported."""
    out = []
    for a in arguments or []:
        val = a.get("value")
        if val is None or "{" in val:
            if a.get("isRequired"):
                notes.append(f"required argument {a.get('name') or a.get('valueHint')!r} "
                             "needs user input and is not part of run.args")
            continue
        if a.get("type") == "named":
            out += [a["name"], val]
        else:
            out.append(val)
    return out


def map_package(pkg, notes):
    """Return (run, env) for one registry package or raise Skip."""
    rtype = pkg.get("registryType")
    if (pkg.get("transport") or {}).get("type") != "stdio":
        raise Skip(f"{rtype} package uses transport {(pkg.get('transport') or {}).get('type')!r}, not stdio")
    ident, ver = pkg.get("identifier") or "", pkg.get("version")
    env = map_env(pkg)
    if rtype == "npm":
        if not validate.is_pinned_version(ver):
            raise Skip(f"npm package {ident} is not pinned (version {ver!r})")
        run = {"command": "npx", "args": ["-y", f"{ident}@{ver}"] + _fixed_args(pkg.get("packageArguments"), notes)}
    elif rtype == "pypi":
        if not validate.is_pinned_version(ver):
            raise Skip(f"pypi package {ident} is not pinned (version {ver!r})")
        run = {"command": "uvx", "args": [f"{ident}=={ver}"] + _fixed_args(pkg.get("packageArguments"), notes)}
    elif rtype == "oci":
        image = ident
        if ver and ":" not in image.rsplit("/", 1)[-1] and "@" not in image:
            image = f"{image}:{ver}"
        if not validate.docker_image_ok(image):
            raise Skip(f"oci image {image} has no pinned tag")
        # docker only sees variables passed with "-e NAME" (value taken from the host env).
        for a in pkg.get("runtimeArguments") or []:
            if a.get("name") == "-e" and a.get("value"):
                m = ENV_ASSIGN_RE.match(a["value"])
                if m and "{" in m.group(2):
                    secret = any(v.get("isSecret") for v in (a.get("variables") or {}).values())
                    env.append(_env_item(m.group(1), a.get("description"), a.get("isRequired"), secret))
                    continue
            if a.get("isRequired"):
                notes.append(f"ignored required docker runtime argument {a.get('name')!r}")
            else:
                notes.append(f"ignored docker runtime argument {a.get('name')!r}")
        env = list({v["name"]: v for v in env}.values())
        args = ["run", "-i", "--rm"]
        for v in env:
            args += ["-e", v["name"]]
        if pkg.get("packageArguments"):
            notes.append("docker packageArguments are not supported and were ignored")
        run = {"command": "docker", "args": args + [image]}
    else:
        raise Skip(f"unknown package type {rtype!r}")
    if rtype != "oci" and pkg.get("runtimeArguments"):
        notes.append(f"{rtype} runtimeArguments were ignored")
    errs = validate.run_errors(run, {v["name"] for v in env})
    if errs:
        raise Skip(f"{rtype} package {ident}: " + "; ".join(errs))
    return run, env


def map_remote(remote):
    url = remote.get("url") or ""
    if "{" in url or remote.get("variables"):
        raise Skip(f"remote {url} is a URL template")
    if not url.startswith("https://") or not validate._is_https(url):
        raise Skip(f"remote {url} is not https")
    if remote.get("headers"):
        raise Skip(f"remote {url} needs HTTP headers, which the contract cannot express")
    return url


def candidates(server):
    """Ordered list of ('package', pkg) / ('remote', remote) candidates."""
    pkgs = server.get("packages") or []
    remotes = server.get("remotes") or []
    out = []
    for kind in ("npm", "pypi", "oci"):
        out += [("package", p) for p in pkgs if p.get("registryType") == kind]
    out += [("package", p) for p in pkgs if p.get("registryType") not in ("npm", "pypi", "oci")]
    http = [r for r in remotes if r.get("type") == "streamable-http"]
    sse = [r for r in remotes if r.get("type") == "sse"]
    out += [("remote", r) for r in (http or sse)]
    return out


def tags_from(record):
    meta = (record.get("server", {}).get("_meta") or {}).get(PUBLISHER) or {}
    tags = []
    for t in meta.get("tags") or []:
        if isinstance(t, str):
            t = re.sub(r"[^a-z0-9.+-]+", "-", t.lower()).strip("-")
            if t and validate.TAG_RE.match(t) and t not in tags:
                tags.append(t)
    return tags[:10]


def convert(record, today):
    """Convert one registry record ({server, _meta}) to a catalog entry, or raise Skip.

    Returns (entry, notes)."""
    server = record.get("server") or {}
    official = (record.get("_meta") or {}).get(OFFICIAL) or {}
    name = server.get("name") or ""
    if official.get("status") != "active":
        raise Skip(f"status is {official.get('status')!r}, not active")
    if official.get("isLatest") is not True:
        raise Skip(f"version {server.get('version')} is not the latest")
    repo = (server.get("repository") or {}).get("url")
    source = next((u for u in (repo, server.get("websiteUrl")) if validate._is_https(u or "")), None)
    if not source:
        raise Skip("no https repository or website URL for source")
    title = one_line(server.get("title") or name, validate.TITLE_MAX)
    summary = one_line(server.get("description"), validate.SUMMARY_MAX)
    if not summary:
        raise Skip("no description")

    reasons = []
    for kind, item in candidates(server):
        notes = []
        try:
            if kind == "package":
                run, env = map_package(item, notes)
                body = {"transport": "stdio", "run": run, "env": env}
            else:
                body = {"transport": "http", "url": map_remote(item), "env": []}
        except Skip as ex:
            reasons.append(str(ex))
            continue
        entry = {"id": make_id(name), "title": title, "summary": summary, "trust": "registry",
                 "registry_name": name, **body, "capabilities": [], "tags": tags_from(record),
                 "source": source, "added": today}
        return validate.order_entry(entry), notes
    raise Skip("no usable package or remote: " + ("; ".join(reasons) or "none offered"))


def merge(catalog, entry):
    """Add or update a registry entry. Returns 'added', 'updated', 'unchanged' or raises Skip."""
    entries = catalog["entries"]
    by_name = next((e for e in entries if e.get("registry_name") == entry["registry_name"]), None)
    if by_name is not None and by_name.get("trust") != "registry":
        raise Skip(f"existing {by_name['trust']} entry {by_name['id']} has this registry_name; left untouched")
    if by_name is not None:
        new = dict(entry, id=by_name["id"], added=by_name.get("added", entry["added"]))
        # keep hand-curated capabilities and tags
        new["capabilities"] = by_name.get("capabilities") or entry["capabilities"]
        new["tags"] = by_name.get("tags") or entry["tags"]
        new = validate.order_entry(new)
        if new == by_name:
            return "unchanged"
        entries[entries.index(by_name)] = new
        return "updated"
    clash = next((e for e in entries if e.get("id") == entry["id"]), None)
    if clash is not None:
        raise Skip(f"id collision with existing {clash.get('trust')} entry {clash['id']} "
                   f"({clash.get('registry_name', 'no registry_name')})")
    entries.append(entry)
    return "added"


def load_catalog(path):
    if not os.path.exists(path):
        return {"version": 1, "updated": "", "entries": []}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Import MCP Registry servers as trust 'registry'.")
    ap.add_argument("--catalog", default="catalog.json")
    ap.add_argument("--name", action="append", default=[], help="exact registry name (repeatable)")
    ap.add_argument("--search", action="append", default=[],
                    help="registry name substring search, min 3 chars (repeatable)")
    ap.add_argument("--limit", type=int, default=None, help="add at most N new entries")
    ap.add_argument("--dry-run", action="store_true", help="print the result instead of writing")
    a = ap.parse_args(argv)

    catalog = load_catalog(a.catalog)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    today = now.date().isoformat()

    def records():
        for n in a.name:
            try:
                yield fetch_by_name(n)
            except Exception as ex:
                print(f"skip {n}: cannot fetch: {ex}", file=sys.stderr)
        for s in a.search:
            yield from iter_servers(s)
        if not a.name and not a.search:
            yield from iter_servers()

    counts = {"added": 0, "updated": 0, "unchanged": 0, "skipped": 0}
    seen = set()
    for rec in records():
        name = (rec.get("server") or {}).get("name", "?")
        if name in seen:
            continue
        seen.add(name)
        if a.limit is not None and counts["added"] >= a.limit:
            break
        try:
            entry, notes = convert(rec, today)
            result = merge(catalog, entry)
        except Skip as ex:
            counts["skipped"] += 1
            print(f"skip {name}: {ex}", file=sys.stderr)
            continue
        counts[result] += 1
        print(f"{result} {entry['id']} <- {name}", file=sys.stderr)
        for n in notes:
            print(f"  note {entry['id']}: {n}", file=sys.stderr)

    catalog["entries"].sort(key=lambda e: e.get("id", ""))
    if counts["added"] or counts["updated"] or not catalog.get("updated"):
        catalog["updated"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    catalog = {"version": 1, "updated": catalog["updated"], "entries": catalog["entries"]}
    text = validate.dump_catalog(catalog)
    print(" ".join(f"{k}={v}" for k, v in counts.items()), file=sys.stderr)
    if a.dry_run:
        sys.stdout.write(text)
    else:
        with open(a.catalog, "w", encoding="utf-8") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
