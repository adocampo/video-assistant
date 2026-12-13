#!/usr/bin/env python3
"""Sets a new version in one shot: vass/__init__.py + git tag.

    ./scripts/bump_version.py 1.1.0            # tag v1.1.0
    ./scripts/bump_version.py 1.1.0 --push     # and also pushes commit+tag

pyproject.toml no carries a version anymore: it is read from
vass/__init__.py via setuptools.dynamic, so there is only one literal to
touch. In a git checkout, the UI shows the result of `git describe` (e.g.
«1.1.0+2-gdeadbee» two commits after the tag), so you can also see where
you are between releases.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "vass" / "__init__.py"
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-.](?:dev|rc|b)\d+)?$")


def run(*args: str) -> str:
    return subprocess.run(args, cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("version", help="e.g. 1.1.0 or 1.2.0.dev1")
    ap.add_argument("--push", action="store_true",
                    help="git push + tag push when done")
    a = ap.parse_args()
    if not SEMVER.match(a.version):
        sys.exit(f"invalid version: {a.version!r} (expected e.g. 1.1.0)")

    src = INIT.read_text()
    new = re.sub(r'__version__ = "[^"]*"', f'__version__ = "{a.version}"', src)
    if new == src:
        sys.exit("did not find __version__ in vass/__init__.py")
    INIT.write_text(new)
    print(f"vass/__init__.py → {a.version}")

    tag = f"v{a.version}"
    run("git", "add", "vass/__init__.py")
    run("git", "commit", "-m", f"release: {tag}")
    run("git", "tag", tag)
    print(f"tag {tag} created")

    if a.push:
        run("git", "push")
        run("git", "push", "origin", tag)
        print("pushed (commit + tag)")
    else:
        print("local commit and tag; use --push to push them")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
