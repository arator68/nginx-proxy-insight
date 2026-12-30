"""Verify the exact ZIP produced by validation before drafting a release."""

import argparse
import json
import re
from pathlib import Path
from zipfile import ZipFile


def verify_release(path: Path, expected: str) -> str:
    """Return the version only for an intact, matching stable package."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", expected):
        raise ValueError("Expected an explicit stable version X.Y.Z")
    with ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("Corrupt release archive")
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError("Duplicate archive entries")
        if "__init__.py" not in names or "manifest.json" not in names:
            raise ValueError("Integration package must have a flat root")
        manifest = json.loads(archive.read("manifest.json"))
    if manifest.get("domain") != "nginx_proxy_insight":
        raise ValueError("Wrong integration domain")
    if manifest.get("version") != expected:
        raise ValueError("Packaged version does not match the requested version")
    return expected


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    print(verify_release(args.archive, args.version))
