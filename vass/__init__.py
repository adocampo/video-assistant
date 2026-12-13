"""Video Assistant — video aggregator with player profiles."""
# Source of truth for the version: this literal. pyproject reads it from here
# (setuptools.dynamic) and scripts/bump_version.py updates it along with the tag.
# In a git checkout, version_string() also asks git for the real tag, so the
# UI always shows what is actually running (e.g. «1.0.0+3-gabc1234» three
# commits after the v1.0.0 tag).
__version__ = "1.1.0"

_git_ver: str | None = None


def version_string() -> str:
    """Version for the UI: the git tag if we're in a checkout, otherwise the
    literal above (wheel install, docker without .git…)."""
    global _git_ver
    if _git_ver is None:
        _git_ver = __version__
        try:
            import subprocess
            from pathlib import Path
            out = subprocess.run(
                ["git", "describe", "--tags", "--abbrev=7"],
                cwd=Path(__file__).parent, capture_output=True, text=True,
                timeout=2).stdout.strip()
            if out:                       # v1.0.0 | v1.0.0-3-gabc1234 (-dirty)
                out = out.lstrip("v")
                base, _, rest = out.partition("-")
                _git_ver = base if not rest else f"{base}+{rest}"
        except Exception:
            pass                          # no git: the literal wins
    return _git_ver
