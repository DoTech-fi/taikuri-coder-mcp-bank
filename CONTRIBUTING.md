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

`.github/workflows/verified-gate.yml` runs on `pull_request_target` only, so GitHub always uses the
workflow file from the base branch. It does not re-run by itself when a review arrives: after approving,
a maintainer presses "Re-run jobs" on the `verified-gate` check, and it reads the new reviews. (It has no
`pull_request_review` trigger on purpose: that event runs the workflow file of the PR's merge ref, which the
PR itself can edit.) It has read-only permissions and never runs code from the PR:

1. It fetches the **current tip** of the base branch inside the job, and takes `tools/` and
   `.github/MAINTAINERS` from that tip. If a trusted file is missing there, it fails closed.
2. It fetches the PR head and checks that it is the head SHA from the event.
3. It merges the head into the tip with `git merge-tree` and reads `catalog.json` from the merge
   result only as data. A merge conflict fails the job.
4. It runs the tip's `tools/validate.py` on the merged catalog.
5. It fetches the PR reviews through the GitHub API (as data) and runs the tip's
   `tools/check_verified.py`, comparing the merged catalog with the tip's catalog.

An id is **gated** when:

- an entry that is `verified` in the merged catalog differs in any field from the tip's entry (a
  promotion, a new verified entry or any edit to one); or
- an entry that is `verified` on the tip is changed, demoted or removed.

Gated changes need an **APPROVED review on the PR's current head SHA** by a login listed in
`.github/MAINTAINERS` who is **not the PR author**. An approval of an older commit does not count. A
later `CHANGES_REQUESTED` from the same reviewer cancels their approval, and so does a dismissal. Duplicate
ids in either catalog always fail.

### Branch protection (repository settings)

A repository cannot enforce its own protection. These settings on `main` are **REQUIRED**; without
them the checks above can be bypassed:

- Require a pull request before merging.
- Require branches to be up to date before merging, or use a merge queue. Otherwise the gate may have
  judged a stale base.
- Dismiss stale pull request approvals when new commits are pushed.
- Require approval of the most recent reviewable push.
- Require review from Code Owners. `.github/CODEOWNERS` assigns `/.github/`, `/tools/`, `/schema/` and
  `/catalog.json` to `@dotech/taikuri-coder-mcp-bank-maintainers` (a placeholder team: create it, or
  replace it with real logins). This also protects the gate workflow itself: a change to `.github/` must never merge
  without maintainer review. A merge queue (which re-runs the checks on the merge result, just before the merge)
  is REQUIRED for the gate to be trustworthy: without it a green check can outlive a dismissed approval or a
  "changes requested" review. If you do not use a merge queue, a maintainer must press "Re-run jobs" on
  `verified-gate` after every dismissal or change request, and again right before merging.
- Require the status checks `validate` and `verified-gate` to pass.
- Include administrators (do not allow bypassing these settings), and restrict who can push to `main`.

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
4. **Open a pull request** that contains only this change. Another maintainer (not you) must approve it
   on the latest commit. The gate does not accept the author's own approval.
5. **When the version changes,** a verified entry has to be reviewed again before the pin is bumped.
   Otherwise, set `trust` back to `registry` or `community` and remove the three `verified_*` fields.
   The importer never touches verified entries, so this is always a manual pull request.
