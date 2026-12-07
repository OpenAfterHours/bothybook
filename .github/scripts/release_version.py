"""Resolve the version for a release and write it into pyproject.toml.

Usage: release_version.py REQUEST [--pyproject PATH] [--dry-run]

REQUEST is ``patch``, ``minor`` or ``major`` (bumped from the version in
pyproject.toml) or an explicit PEP 440 version such as ``1.2.3``.

Refuses a version whose ``v<version>`` tag already exists, or that is not newer
than every version already on PyPI. Prints ``previous=``, ``version=`` and
``tag=`` lines for ``$GITHUB_OUTPUT``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from packaging.version import InvalidVersion, Version

BUMPS = ("major", "minor", "patch")


class ReleaseError(Exception):
    pass


def resolve(request: str, current: str) -> Version:
    if request in BUMPS:
        base = Version(current)
        if base.pre or base.post or base.dev or base.local or len(base.release) > 3:
            raise ReleaseError(
                f"Cannot apply a {request} bump to {current}; request an explicit version instead."
            )
        major, minor, patch = (*base.release, 0, 0)[:3]
        if request == "major":
            return Version(f"{major + 1}.0.0")
        if request == "minor":
            return Version(f"{major}.{minor + 1}.0")
        return Version(f"{major}.{minor}.{patch + 1}")
    try:
        version = Version(request)
    except InvalidVersion:
        raise ReleaseError(
            f"{request!r} is neither patch, minor, major nor a valid version."
        ) from None
    if str(version) != request or version.local:
        raise ReleaseError(f"Write the version as {version.public}, not {request!r}.")
    return version


def published_versions(project: str) -> list[Version]:
    url = f"https://pypi.org/pypi/{project}/json"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            releases = json.load(response)["releases"]
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return []
        raise
    versions = []
    for name in releases:
        try:
            versions.append(Version(name))
        except InvalidVersion:
            pass
    return versions


def tag_exists(tag: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--quiet", "--verify", f"refs/tags/{tag}"],
        capture_output=True,
    )
    return result.returncode == 0


def write_version(path: Path, text: str, version: Version) -> None:
    section = re.search(r"(?ms)^\[project\][ \t]*$(.*?)(?=^\[|\Z)", text)
    if section is None:
        raise ReleaseError(f"No [project] table in {path}.")
    body, count = re.subn(
        r'(?m)^(version\s*=\s*")[^"]*(")',
        rf"\g<1>{version}\g<2>",
        section.group(1),
        count=1,
    )
    if count != 1:
        raise ReleaseError(f"No static project version in {path}.")
    path.write_text(text[: section.start(1)] + body + text[section.end(1) :])
    if tomllib.loads(path.read_text())["project"]["version"] != str(version):
        raise ReleaseError(f"Rewriting the version in {path} did not take effect.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("request", help="patch, minor, major or an explicit version")
    parser.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
    parser.add_argument(
        "--dry-run", action="store_true", help="check and print, but leave pyproject.toml alone"
    )
    args = parser.parse_args(argv)

    try:
        text = args.pyproject.read_text()
        project = tomllib.loads(text)["project"]
        current = project["version"]
        version = resolve(args.request.strip(), current)
        tag = f"v{version}"

        if tag_exists(tag):
            raise ReleaseError(f"Tag {tag} already exists.")
        published = published_versions(project["name"])
        if version in published:
            raise ReleaseError(f"{project['name']} {version} is already on PyPI.")
        if published and version <= max(published):
            raise ReleaseError(
                f"{version} is not newer than {max(published)}, the latest on PyPI."
            )

        if not args.dry_run and str(version) != current:
            write_version(args.pyproject, text, version)
    except ReleaseError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1

    print(f"previous={current}")
    print(f"version={version}")
    print(f"tag={tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
