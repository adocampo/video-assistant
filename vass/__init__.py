"""Video Assistant — agregador de vídeo con perfiles de reproductor."""
# Fuente de verdad de la versión: este literal. pyproject lo lee de aquí
# (setuptools.dynamic) y scripts/bump_version.py lo actualiza junto al tag.
# En un checkout de git, version_string() además pregunta a git por el tag
# real, así que la UI siempre muestra lo que de verdad está ejecutándose
# (p. ej. «1.0.0+3-gabc1234» tres commits después de la etiqueta v1.0.0).
__version__ = "1.0.0"

_git_ver: str | None = None


def version_string() -> str:
    """Versión para la UI: el tag de git si estamos en un checkout, si no,
    el literal de arriba (instalación por wheel, docker sin .git…)."""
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
            pass                          # sin git: el literal manda
    return _git_ver
