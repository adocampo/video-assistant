"""Análisis ligero del contenido de una fuente de ficheros.

Al añadir una fuente local/NFS/SMB interesa saber de qué va lo que guarda
(¿series? ¿películas?) para encajarla en la librería correcta. No hace
falta un escaneo tipo Plex: con mirar la estructura y los nombres de los
vídeos sobra para un veredicto, y eso permite responder en segundos incluso
en montajes lentos (los presupuestos de entradas/tiempo cortan si la
montaña se pone rara).
"""
from __future__ import annotations

import os
import re
import time

from .fsutil import VIDEO_EXT

# «S01E02», «s1 e2», «1x07», «T01E03» — lo de siempre en nombres de episodio
_EP_RE = re.compile(r"(?:^|[.\s_-])[sst][\s._-]?\d{1,2}[\s._-]?e[\s._-]?\d{1,3}"
                    r"|\b\d{1,2}x\d{2,3}\b|[.\s_-]e\d{1,3}[.\s_-]", re.IGNORECASE)
# carpetas de temporada: «Season 1», «Temporada 2», «T01», «Staffel 3»
_SEASON_DIR_RE = re.compile(r"^(?:season|temporada|staffel|serie)\s?\d+$|^t\d{1,2}$",
                            re.IGNORECASE)
# año entre corchetes/paréntesis/ptos: «(2010)», «[1999]», «.2014.» o a final
_YEAR_RE = re.compile(r"[\[(.](19|20)\d{2}(?:[\])._ ]|$)")
# basura de nombre que no aporta al título de peli
_JUNK_RE = re.compile(r"(?i)[\s._\-\[]*\b(1080p|720p|2160p|4k|x264|x265|h264|h265|"
                      r"hevc|avc|xvid|divx|web-?dl|webrip|bluray|bdrip|dvdrip|"
                      r"hdr10\+?|aac\d?.*|ac3.*|dts.*|multi|sub|espa[nñ]ol|"
                      r"castellano|latino|vostfr?)\b.*$")


def _movie_title(fname: str) -> str:
    """Título de peli a partir del nombre de fichero: sin extensión, sin
    año ni basura de rezilla. Si no queda nada, el nombre tal cual."""
    base = os.path.splitext(fname)[0]
    t = _JUNK_RE.sub("", base)
    t = _YEAR_RE.sub(" ", t)
    t = t.replace(".", " ")
    t = re.sub(r"^[\s._\[\]()_-]+|[\s._\[\]()_-]+$", "", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t or base


def scan(root, max_entries: int = 6000, max_depth: int = 4,
         budget: float = 12.0) -> dict:
    """Recorre `root` (poco y a ras) y clasifica lo que encuentra.

    Devuelve {shows: {n, samples}, movies: {n, samples}, videos, verdict,
    truncated}. `verdict`: shows | movies | mixed | empty."""
    t0 = time.time()
    left = [max_entries]          # caja con una lista: nonlocal sin clase
    seen_dirs: set[tuple[int, int]] = set()
    series: dict[str, int] = {}   # nombre de serie -> episodios vistos
    movies: dict[str, int] = {}   # título de peli -> copias
    videos = 0
    truncated = False

    def walk(d: str, depth: int):
        nonlocal truncated, videos
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            if left[0] <= 0 or time.time() - t0 > budget:
                truncated = True
                return
            left[0] -= 1
            name = e.name
            low = name.lower()
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if depth < max_depth:
                    try:
                        st = e.stat(follow_symlinks=False)
                        key = (st.st_dev, st.st_ino)
                        if st.st_ino and key in seen_dirs:
                            continue        # bucle (backups con proc/self/…)
                        seen_dirs.add(key)
                    except OSError:
                        pass
                    walk(e.path, depth + 1)
                continue
            ext = low.rsplit(".", 1)[-1] if "." in low else ""
            if ext not in VIDEO_EXT:
                continue
            videos += 1
            parent = os.path.basename(d)
            grand = os.path.basename(os.path.dirname(d))
            in_season_dir = bool(_SEASON_DIR_RE.match(parent))
            if _EP_RE.search(name) or (in_season_dir and depth >= 2):
                # episodio: la serie es el abuelo si hay carpeta de temporada
                show = grand if in_season_dir and grand else \
                       (parent if parent not in ("", ".") else _movie_title(name))
                if show:
                    series[show] = series.get(show, 0) + 1
            else:
                movies[_movie_title(name)] = movies.get(_movie_title(name), 0) + 1

    walk(str(root), 0)

    def top(d: dict, n: int = 6):
        return sorted(d, key=lambda k: (-d[k], k.lower()))[:n]

    ns, nm = len(series), len(movies)
    if not ns and not nm:
        verdict = "empty"
    elif ns and nm:
        # una cosa aplasta a la otra: se nombra el dominante
        verdict = "mixed" if min(ns, nm) * 4 > max(ns, nm) else \
                  ("shows" if ns > nm else "movies")
    else:
        verdict = "shows" if ns else "movies"
    return {
        "shows": {"n": ns, "samples": top(series)},
        "movies": {"n": nm, "samples": top(movies)},
        "videos": videos,
        "verdict": verdict,
        "truncated": truncated,
        "seconds": round(time.time() - t0, 1),
    }
