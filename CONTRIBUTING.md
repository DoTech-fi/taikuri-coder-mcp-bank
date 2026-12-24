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
   - Pin exact versions: `npx -y pkg@1.2.3`, `uvx pkg==1.2.3`, `docker run -i --rm ... image:1.2.3` (or `@sha256:...`).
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
| `python3 tools/validate.py catalog.json` checks every contract rule: fields, pinned versions, command allowlist, shell metacharacters, https only, docker flags, unique and sorted ids, verified fields, formatting | yes |
| `python3 tools/validate.py catalog.json --online` checks that each npm and pypi version exists. A 404 is an error, network trouble is a warning, and docker is skipped. | no (`continue-on-error`) |
| `verified-gate` (pull requests only) fails if an entry becomes `verified`, or a `verified` entry changes, and the PR author is not in `.github/MAINTAINERS` on the base branch | yes |

## Promoting an entry to verified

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
