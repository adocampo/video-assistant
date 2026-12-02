#!/usr/bin/env python3
"""Pone una versión nueva en un solo golpe: vass/__init__.py + git tag.

    ./scripts/bump_version.py 1.1.0            # tag v1.1.0
    ./scripts/bump_version.py 1.1.0 --push     # y además empuja commit+tag

pyproject.toml ya no lleva versión: la lee de vass/__init__.py vía
setuptools.dynamic, así que solo hay un literal que tocar. En un checkout
con git, la UI muestra el resultado de `git describe` (p. ej.
«1.1.0+2-gdeadbee» dos commits después del tag), de modo que entre
releases también se ve por dónde vas.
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
    ap.add_argument("version", help="p. ej. 1.1.0 o 1.2.0.dev1")
    ap.add_argument("--push", action="store_true",
                    help="git push + push de tags al terminar")
    a = ap.parse_args()
    if not SEMVER.match(a.version):
        sys.exit(f"versión inválida: {a.version!r} (espero p. ej. 1.1.0)")

    src = INIT.read_text()
    new = re.sub(r'__version__ = "[^"]*"', f'__version__ = "{a.version}"', src)
    if new == src:
        sys.exit("no encontré __version__ en vass/__init__.py")
    INIT.write_text(new)
    print(f"vass/__init__.py → {a.version}")

    tag = f"v{a.version}"
    run("git", "add", "vass/__init__.py")
    run("git", "commit", "-m", f"release: {tag}")
    run("git", "tag", tag)
    print(f"tag {tag} creado")

    if a.push:
        run("git", "push")
        run("git", "push", "origin", tag)
        print("empujado (commit + tag)")
    else:
        print("commit y tag locales; usa --push para empujar")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
