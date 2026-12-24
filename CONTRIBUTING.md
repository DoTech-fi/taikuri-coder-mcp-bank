# Contributing

You need only Python 3. There are no dependencies.

## Add or change an entry

1. Fork the repository and create a branch.
2. Edit `catalog.json`:
   - Keep entries sorted by `id` and use 2-space JSON indentation with a trailing newline.
     (`python3 -c "import json,sys; sys.path.insert(0,'tools'); import validate; c=json.load(open('catalog.json')); open('catalog.json','w').write(validate.dump_catalog(c))"`
     rewrites the file in the canonical format.)
   - Use `"trust": "community"` for anything you add by hand. For servers in the official MCP Registry,
     use `python3 tools/import_registry.py --name <registry name>` instead. It creates a `registry` entry.
   - Use exactly one of these `run` shapes (the validator and the taikuri-coder client both enforce them):
     - `npx`: `["-y", "<npm-name>@<x.y.z>", ...program args]`. The version is a full `x.y.z`
       (prerelease and build suffixes are allowed). No `1.x`, no `1.2`, no git, URL or `github:` specs,
       and no option where the package belongs.
     - `uvx`: `["<pypi-name>==<version>", ...program args]`. The version is a PEP 440 release such as
       `1.2.3`, `1.0rc1`, `1.0.post1` or `1.0.dev2`. Only `==` is accepted (no `@`, no `--from`).
     - `docker`: `["run", "-i", "--rm", "-e", "NAME", ..., "<image>:<tag>"]`. Only `-e NAME` pairs are
       allowed between `--rm` and the image, and each NAME must be declared in `env`. The image is the
       last arg and has an explicit non-`latest` tag or an `@sha256:` digest. No other docker option is
       accepted (`-v`, `--mount`, `--network`, `--privileged`, `--cap-add`, `--user` and so on).
     - Program args are free text, but no arg may contain `;`, `&`, `|`, a backtick, `$`, `(`, `)`, `<`, `>` or a newline.
   - List env variable names only. Never put a value, token or default secret anywhere.
   - Fill `capabilities` honestly (`browser`, `filesystem`, `network`, `shell`, `github-api`, ...).
3. Run the checks locally:
   ```
   python3 -m unittest discover -s tests
   python3 tools/validate.py
   python3 tools/validate.py --online
   ```
4. Open a pull request. Say what the server does and link its source.

## CI checks

`.github/workflows/validate.yml` runs on every pull request and every push to `main`:

| Step | Blocks merge? |
|---|---|
| `python3 -m unittest discover -s tests` | yes |
| `python3 tools/validate.py catalog.json` checks every contract rule: fields, exact `run` shapes, shell metacharacters, https only, docker allowlist, unique and sorted ids, verified fields, formatting (it names the first line that differs) | yes |
| `python3 tools/validate.py catalog.json --online` checks that each npm and pypi version exists. A 404 is an error, network trouble is a warning, and docker is skipped. | no (`continue-on-error`) |

`.github/workflows/verified-gate.yml` runs on `pull_request_target`, so it always uses the base branch's
workflow, scripts and `MAINTAINERS`, with read-only permissions. It reads the PR's `catalog.json` only as
data (`git show`) and never runs code from the PR. It runs the base `tools/validate.py` on the PR catalog,
then the base `tools/check_verified.py`. The gate fails, unless the PR author is listed in the base
`.github/MAINTAINERS`, when any of these happens:

- an entry that is `verified` in the PR differs in any field from the base entry (a promotion, a new
  verified entry or any edit to one);
- an entry that is `verified` on the base branch is changed, demoted or removed.

Duplicate ids in either catalog always fail, and so does a base branch that is missing one of the
trusted files (the gate fails closed).

### Branch protection (repository settings)

A repository cannot enforce its own protection, so an admin must set this up on `main`:

- Require pull requests before merging, with at least one approval.
- Require review from Code Owners. `.github/CODEOWNERS` assigns `/.github/`, `/tools/`, `/schema/` and
  `/catalog.json` to `@dotech/taikuri-coder-mcp-bank-maintainers` (a placeholder team: create it, or
  replace it with real logins).
- Require the `validate` and `verified-gate` status checks to pass.
- Do not allow bypassing these settings, and restrict who can push to `main`.

## Promoting an entry to verified

### Capabilities checklist (fill this in before promoting)

Importer entries leave `capabilities` empty when the registry does not provide them. Before an entry can
become `verified`, a maintainer lists everything it can touch, and the list is never left empty:

- [ ] `filesystem`: reads or writes local files (note in the PR which paths and whether it can write)
- [ ] `network`: makes outbound requests (note which hosts, or "any")
- [ ] `browser`: drives a browser
- [ ] `shell`: runs commands or subprocesses
- [ ] `<service>-api` (for example `github-api`): calls a third-party API with the user's credentials
- [ ] `database`: connects to a database
- [ ] `secrets`: reads credentials beyond the env vars it declares (keychains, config files)
- [ ] `docker`: talks to a Docker daemon
- [ ] anything else it can reach, as a short lowercase word

Only maintainers listed in `.github/MAINTAINERS` can do this. To add a maintainer, open a pull request
that changes that file and get it merged by an existing maintainer.

1. **Pin first.** Review the exact version in `run.args` (or the exact image tag or digest).
   For `http` entries, review the operator and the documentation behind `url`.
2. **Review:**
   - The source at the tag or commit that produced the published package. Check that the published
     npm, PyPI or OCI artifact matches that source and that the repository belongs to the claimed publisher.
   - What the server can touch: filesystem paths, network destinations, shell or process execution,
     and credentials it reads. Update `capabilities` to match.
   - The env variables and whether each one is a secret.
   - Install scripts (`postinstall`, build hooks) and any network calls made at start-up or as telemetry.
   - Open security advisories for the package and its direct dependencies.
3. **Fill the fields:**
   ```json
   "trust": "verified",
   "verified_by": "<your GitHub login>",
   "verified_at": "YYYY-MM-DD",
   "reviewed": "source at tag v1.2.3 (commit abc1234); npm tarball matches"
   ```
   Keep `registry_name` if the entry has one. Run `python3 tools/validate.py`.
4. **Open a pull request** that contains only this change. Another maintainer should approve it.
5. **When the version changes,** a verified entry has to be reviewed again before the pin is bumped.
   Otherwise, set `trust` back to `registry` or `community` and remove the three `verified_*` fields.
   The importer never touches verified entries, so this is always a manual pull request.
