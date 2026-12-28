# MCP bank

A small, public catalog of [MCP](https://modelcontextprotocol.io) servers that tools can install **safely**.
The whole bank is one file, [`catalog.json`](catalog.json). Each entry names exactly what will run, with a
**pinned version**, which environment variables it needs (names only, never values), what it can touch, and
how much anyone has checked it.

It is built for two clients:

- **[llmx](https://github.com/taikuri-infra/llmx)**, a terminal app for local LLMs and MCP servers on Apple Silicon.
- **taikuri-coder**, which installs the same servers for its workers (its client is called `taikuri-mcp`).

Why a bank and not "paste a command from a README"? An MCP server is third-party code that runs on your
machine as you. The bank refuses the usual traps: no `latest`, no unpinned `npx`, no shell tricks
(`; & | $ ( )` and friends), no `docker -v` or `--privileged`, https only. What is left is a command you can
read before it runs.

## Use it from llmx

```
llmx mcp bank github            # search the bank
llmx mcp install <id>           # shows exactly what will run and its trust level, then asks
llmx mcp env <name> <VAR>       # set a variable the server needs (secrets are asked for without echo)
llmx mcp start <name>           # runs it behind a local proxy; prints the URL to give your client
```

In the llmx TUI the same thing is tab 6 (MCP), key `i`. llmx shows the trust level, the command and the
variables before it installs anything, hides secret values from logs and errors, and starts the server with
only the environment you gave it.

For a server that is **not** in the bank (for example a project on your own disk), llmx has
`llmx mcp add-local`. Those servers are marked `local` and are never sent to the bank.

## Use it from your own tool
Fetch `catalog.json` from `main` and follow the [format reference](#format-reference-for-client-authors).
Clients must show the trust level to the user, must refuse any `version` other than `1`, and must run
`run` exactly as written (never through a shell).

## Add a server
Open a pull request that adds one object to `catalog.json` with `"trust": "community"`.

1. Pin an exact version: `uvx name==1.2.3`, `npx -y name@1.2.3`, or `docker run -i --rm ... image:tag`.
2. Read the package before you propose it. Fill `env` honestly (names only; mark real secrets `secret: true`)
   and `capabilities` honestly (`filesystem`, `network`, `browser`, `secrets`, `shell`, ...). If it keeps
   cookies or tokens on disk, or writes files outside its own folder, say so in `capabilities` and in `summary`.
3. Run `python3 tools/validate.py` and `python3 tools/validate.py --online`. CI runs the same checks.
4. In the pull request, link the source, say what the server does, and say what you checked.

Details and the exact rules are in [CONTRIBUTING.md](CONTRIBUTING.md). Registry servers can be imported with
`tools/import_registry.py` (see below). Nobody can add a `verified` entry without a maintainer's review.

## Trust levels

| trust | What it means | What it does NOT mean |
|---|---|---|
| `verified` | A DoTech maintainer reviewed this exact pinned version (the `reviewed` field says what was reviewed, for example "source at tag v0.0.41"). They also recorded `verified_by` and `verified_at`. | It is not a guarantee of safety, a security audit of every dependency, or a claim about any other version. When the pin changes, the entry must be reviewed again. |
| `registry` | When it was imported, the server was listed and active in the official [MCP Registry](https://registry.modelcontextprotocol.io), and the entry was its latest version there. `registry_name` is its name in the registry. The registry checked that the publisher owns that namespace (GitHub account or domain). | Nobody audited the code. The registry checks namespace ownership, not behaviour. A registry entry can still do anything its command allows. |
| `community` | Someone proposed it by pull request and it passed the format and safety checks (pinned versions, command allowlist, no shell metacharacters, https only, no dangerous docker flags). | No code review and no identity check. Read the source before you use it. |

Most entries are `registry` or `community`. Treat both as "someone else's code".

## Format reference (for client authors)

A client fetches the raw file from `main`:

```
https://raw.githubusercontent.com/DoTech-fi/taikuri-coder-mcp-bank/main/catalog.json
```

Its shape:

```json
{
  "version": 1,
  "updated": "2026-12-24T21:41:00Z",
  "entries": [
    {
      "id": "modelcontextprotocol-server-git",
      "title": "Git",
      "summary": "Read, search and manipulate Git repositories: status, diff, log, commit, branch and more",
      "trust": "registry",
      "registry_name": "io.github.modelcontextprotocol/server-git",
      "transport": "stdio",
      "run": {"command": "uvx", "args": ["mcp-server-git==2026.12.18"]},
      "env": [],
      "capabilities": [],
      "tags": [],
      "source": "https://github.com/modelcontextprotocol/servers",
      "added": "2026-12-24"
    }
  ]
}
```

- `version` is always `1`. Clients should refuse any other value.
- Entries are sorted by `id`. Ids are unique and stay the same over time.
- **Formatting:** the file is exactly Python's `json.dumps(catalog, indent=2)` followed by one `"\n"`.
  Non-ASCII is escaped as `\uXXXX`, `& < >` are written as they are, and the separators are `", "` and
  `": "`. Any tool that writes the file, including the taikuri-mcp client, must produce these exact
  bytes. `validate.py` reports the first line that differs.
- `transport` is `stdio` (start `run.command` with `run.args`) or `http` (connect to `url`).
- `run.command` is always one of `npx`, `uvx` or `docker`, in exactly one shape each:
  - `npx -y <name>@<x.y.z> [program args]`
  - `uvx <name>==<version> [program args]`
  - `docker run -i --rm [-e NAME]... <image>:<tag|@sha256:digest>`, where only declared `-e NAME`
    pairs are allowed and the image comes last

  The exact patterns are in the schema and in `tools/validate.py`. See CONTRIBUTING.md.
- `env` lists what the user must provide: `name`, `required`, `secret`, `description`.
  Docker entries pass env names through as `-e NAME` before the image, so the value comes from the
  environment of the process that starts docker. Every `-e NAME` must be declared in `env`.
- `capabilities` says what the server can touch (`browser`, `filesystem`, `network`, ...). It may be empty.
  An empty list means "not yet curated". It does not mean "touches nothing".

The full contract is in [`schema/entry.schema.json`](schema/entry.schema.json) and
[`schema/catalog.schema.json`](schema/catalog.schema.json). [`tools/validate.py`](tools/validate.py)
is the reference implementation, and CI runs it on every change.

## Adding an entry (all the ways)

### By hand

1. Add an object to `entries` in `catalog.json`, in id order, with `"trust": "community"`.
2. Run `python3 tools/validate.py` until it prints `OK`, then `python3 tools/validate.py --online`.
3. Open a pull request. See [CONTRIBUTING.md](CONTRIBUTING.md).

### With taikuri-mcp

The taikuri-mcp CLI has a `taikuri-mcp bank add` command for proposing entries (and `taikuri-mcp bank publish <id>`
to open the pull request). Its options are in the taikuri-mcp documentation. Whatever it produces must pass `tools/validate.py` and arrive
here as a pull request like any other change. New entries are `community` or `registry`, never
`verified`.

### From the MCP Registry

```
python3 tools/import_registry.py --name io.github.microsoft/playwright-mcp
python3 tools/import_registry.py --search filesystem --limit 5 --dry-run
```

The importer only writes `registry` entries. It never changes `verified` or `community` entries.

- It keeps only records whose `status` is `active` and that are the latest version.
- It picks the first option that satisfies the contract, in this order: npm package (`npx -y pkg@ver`),
  pypi package (`uvx pkg==ver`), oci package (`docker run -i --rm [-e NAME ...] image:tag`),
  streamable-http remote, sse remote. sse is used only when no streamable-http remote exists, and
  both kinds of remote become `transport: "http"`.
- It skips a record, and says why, when nothing satisfies the contract. Reasons include:
  - an unpinned version or a `:latest` image
  - a non-https or templated URL
  - a remote that needs HTTP headers
  - an `mcpb` or other unknown package type
  - an env name that breaks the contract
  - no https source URL
  - an id collision
- **Id rule:** take the registry name, strip a leading `io.github.`, lowercase it, replace each run of
  characters outside `[a-z0-9]` with `-`, trim `-`, and cut it to 64 characters. For example,
  `io.github.microsoft/playwright-mcp` becomes `microsoft-playwright-mcp` and `com.stripe/mcp`
  becomes `com-stripe-mcp`. Existing entries are matched by `registry_name` first, so their id and
  `added` never change. Hand-curated `capabilities` and `tags` are kept.
- **Contract gaps:**
  - The contract has no field for HTTP headers, so remotes that need them are skipped.
  - Docker args cannot follow the image, and only `-e NAME` options are allowed, so a server that needs
    container args, ports or volumes cannot be expressed.
  - Arguments that need user input (for example, the filesystem server's allowed directory) are not
    added to `run.args`. The importer prints a note, and the client must ask the user and append them.
  - Docker runtime arguments other than `-e NAME={value}` (for example, `-p`) are dropped.
  - Pypi versions that are not plain PEP 440 releases are skipped.

## How verification works

Only maintainers listed in [`.github/MAINTAINERS`](.github/MAINTAINERS) can authorise adding,
changing or removing a `verified` entry. The `verified-gate` workflow merges the PR into the current
tip of the base branch without running any PR code. It then compares the catalogs and requires an
approving review on the PR's head commit by a maintainer who is not the PR author. The scripts and the
maintainer list come from the base tip. These protections only bind once branch protection requires
them; see [CONTRIBUTING.md](CONTRIBUTING.md#branch-protection-repository-settings). The review steps
are in [CONTRIBUTING.md](CONTRIBUTING.md#promoting-an-entry-to-verified).

## License

MIT, see [LICENSE](LICENSE).
