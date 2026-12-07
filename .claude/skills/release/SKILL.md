---
name: release
description: Release a new version of bothybook to PyPI. Bumps the version in pyproject.toml, commits and tags it on main, publishes through PyPI trusted publishing and creates the GitHub release, all in one run of the Release workflow. Use only when the user explicitly asks to release, publish or ship a new bothybook version.
argument-hint: "[patch | minor | major | X.Y.Z]"
---

# Release bothybook

Requested version: `$ARGUMENTS` (if empty, use `patch`).

Releases are made by `.github/workflows/workflow.yml` ("Release") on GitHub. It is the
only workflow PyPI trusts for `bothybook`, so never build and upload from this machine
with twine, `uv publish` or an API token. The workflow:

1. runs the full test suite (`test.yml`) against `main`,
2. sets the version in `pyproject.toml`, commits `Release X.Y.Z` to `main` and tags `vX.Y.Z`,
3. builds the sdist and wheel, checks them, then pushes the commit and tag together,
4. publishes to PyPI from the `pypi` environment using trusted publishing,
5. creates the GitHub release `vX.Y.Z` with generated notes and the built files attached.

It releases what is on `main` on GitHub, not this checkout. Run every command below from
the repository root.

## 1. Check what will be released

```bash
git fetch --quiet origin main --tags
git log --oneline origin/main..HEAD
```

If that lists commits, they will **not** be in the release. Tell the user and ask whether
to continue before going on; they may want them merged into `main` first.

## 2. Resolve the version

Preview against `main`'s `pyproject.toml`, the existing tags and PyPI, with the same
script the workflow uses:

```bash
preview="$(mktemp -d)"
git show origin/main:pyproject.toml > "$preview/pyproject.toml"
uv run --quiet --no-project --with packaging python .github/scripts/release_version.py "<requested>" --pyproject "$preview/pyproject.toml" --dry-run
```

It prints `previous=`, `version=` and `tag=`. If it fails, report the error and stop:
it rejects a tag that already exists and any version not newer than the latest on PyPI.
Tell the user in one line which version is being released and the version it replaces.

## 3. Start the release

Pass the resolved explicit version (not `patch`), so the run releases exactly what you
announced:

```bash
gh api -X POST repos/OpenAfterHours/bothybook/actions/workflows/workflow.yml/dispatches \
  -f ref=main -f "inputs[version]=<version>"
```

Then find the run (check that `created_at` is after your dispatch; it can take a few
seconds to appear):

```bash
gh api "repos/OpenAfterHours/bothybook/actions/workflows/workflow.yml/runs?event=workflow_dispatch&per_page=1" \
  --jq '.workflow_runs[0] | {id, status, conclusion, created_at, html_url}'
```

Give the user the run's `html_url`.

## 4. Wait for it to finish

A release usually takes 3 to 6 minutes, most of it the Windows test job. Wait in the
background (a background command or Monitor, not a foreground sleep):

```bash
until [ "$(gh api repos/OpenAfterHours/bothybook/actions/runs/<run-id> --jq .status)" = completed ]; do sleep 20; done
gh api repos/OpenAfterHours/bothybook/actions/runs/<run-id>/jobs --jq '.jobs[] | {name, conclusion}'
```

## 5. Confirm and report

On success, confirm PyPI serves the version (allow a minute for its CDN):

```bash
curl -fsS https://pypi.org/pypi/bothybook/<version>/json | python3 -c "import json,sys; print(json.load(sys.stdin)['info']['version'])"
```

Report the PyPI page `https://pypi.org/project/bothybook/<version>/` and the GitHub release
`https://github.com/OpenAfterHours/bothybook/releases/tag/v<version>`. `main` now has a
`Release <version>` commit, so local branches should pull or rebase before the next change.

## If the run fails

Read the failed job's log (`gh api repos/OpenAfterHours/bothybook/actions/jobs/<job-id>/logs`),
then act by which job failed:

- **default-branch, test or prepare**: nothing was pushed or published. Report the cause.
  Once it is fixed on `main`, start the release again from step 2.
- **publish**: the `Release` commit and tag are on `main` but PyPI does not have the version.
  The usual cause is a trusted publisher mismatch. PyPI must list owner `OpenAfterHours`,
  repository `bothybook`, workflow `workflow.yml` and environment `pypi` (or no environment).
  Once fixed, re-run only the failed jobs, which reuses the built files:
  `gh api -X POST repos/OpenAfterHours/bothybook/actions/runs/<run-id>/rerun-failed-jobs`.
  Do not dispatch again: the tag exists, so the same version would be refused.
- **github-release**: the version is on PyPI. Re-run the failed jobs as above.

Never delete or move the tag of a version that reached PyPI, and never reuse a version
number: PyPI refuses a version once it has been uploaded, even if it was deleted later.
