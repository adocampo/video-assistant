"""File sources (local / NFS / CIFS): mounts and safe browsing.

Mounting: we try plain `mount` first (root inside the container) and if that
fails `sudo -n mount` (bare-metal development instance). Mount points live
under DATA_DIR/mounts/<source_id> and are remounted at server startup.
"""
import os
import subprocess
from pathlib import Path

from . import config

VIDEO_EXT = {"mkv", "mp4", "avi", "mov", "m4v", "webm", "ts", "m2ts", "flv",
             "wmv", "mpg", "mpeg", "mts", "iso", "strm"}


def mounts_dir() -> Path:
    d = config.DATA_DIR / "mounts"
    d.mkdir(parents=True, exist_ok=True)
    # absolute: mount.cifs resolves `credentials=` from its own CWD (sudo);
    # with a relative VASS_DATA_DIR (./data) you'd get "No such file or directory"
    return d.resolve()


def mount_point(source_id: int) -> Path:
    return mounts_dir() / str(source_id)


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stderr or r.stdout).strip()
    except FileNotFoundError:
        return 127, f"command not available: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def _mount(cmd: list[str]) -> tuple[bool, str]:
    code, err = _run(cmd)
    if code == 0:
        return True, ""
    code2, err2 = _run(["sudo", "-n"] + cmd)
    return code2 == 0, (err2 or err)


def is_mounted(mp: Path) -> bool:
    try:
        for line in Path("/proc/mounts").read_text().splitlines():
            if line.split()[1] == str(mp):
                return True
    except Exception:
        pass
    return False


def mount_nfs(mp: Path, server: str, export: str, options: str = "") -> tuple[bool, str]:
    mp.mkdir(parents=True, exist_ok=True)
    cmd = ["mount", "-t", "nfs"]
    if options:
        cmd += ["-o", options]
    cmd += [f"{server}:{export}", str(mp)]
    return _mount(cmd)


def mount_cifs(mp: Path, server: str, share: str, username: str,
               password: str, options: str = "") -> tuple[bool, str]:
    mp.mkdir(parents=True, exist_ok=True)
    opts = []
    if username:
        # credentials in a file (600): the password doesn't end up in `ps`
        cred = mp.parent / f".cred-{mp.name}"
        cred.write_text(f"username={username}\npassword={password}\n")
        cred.chmod(0o600)
        opts.append(f"credentials={cred}")
    else:
        opts.append("guest")
    if options:
        opts.append(options)
    return _mount(["mount", "-t", "cifs", "-o", ",".join(opts),
                   f"//{server}/{share}", str(mp)])


def umount(mp: Path) -> tuple[bool, str]:
    if not is_mounted(mp):
        return True, ""
    code, err = _run(["umount", str(mp)])
    if code != 0:
        code, err = _run(["sudo", "-n", "umount", str(mp)])
    return code == 0, err


def safe_join(root: Path, rel: str) -> Path:
    """Joins root+rel preventing escape (`..`, absolute paths…)."""
    root = root.resolve()
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        raise ValueError("path outside the source")
    return p


def ls(root: Path, rel: str) -> list[dict]:
    d = safe_join(root, rel)
    if not d.is_dir():
        raise ValueError("not a directory")
    # an NFS with root_squash or a dead mount can deny scandir of a specific
    # folder: we translate it into a comprehensible error (400), not a 500
    try:
        entries = list(os.scandir(d))
    except PermissionError:
        raise ValueError("no permission to list this folder")
    except OSError as e:
        raise ValueError(f"cannot list (mount down?): {e.strerror}")
    out = []
    for e in sorted(entries, key=lambda x: (not x.is_dir(), x.name.lower())):
        if e.name.startswith("."):
            continue
        try:
            is_dir = e.is_dir()
            size = None if is_dir else e.stat().st_size
        except OSError:
            continue
        ext = e.name.rsplit(".", 1)[-1].lower() if "." in e.name else ""
        out.append({"name": e.name, "dir": is_dir, "size": size,
                    "video": ext in VIDEO_EXT})
    return out
