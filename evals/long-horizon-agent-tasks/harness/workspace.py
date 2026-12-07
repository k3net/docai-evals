"""Packing a finished workspace into work.tar.gz, and unpacking it again for grading and judging.

Both directions must survive whatever an agent leaves behind (a file with mode 000, a FIFO, a link to an absolute
path), because a run that cannot be packed or unpacked is a run that cannot be scored. Nothing here raises for a
single bad entry: the entry is left out and reported.
"""
from __future__ import annotations

import os
import posixpath
import stat
import tarfile
from pathlib import Path, PurePosixPath


def pack(work: Path, tar_path: Path, skip_top: tuple[str, ...] = ("input",)) -> list[str]:
    """Tar the workspace without its input/. Returns the entries that were left out, with the reason."""
    skipped: list[str] = []
    with tarfile.open(tar_path, "w:gz") as tar:
        for root, dirs, files in os.walk(work, followlinks=False):
            if Path(root) == work:
                dirs[:] = [d for d in dirs if d not in skip_top]
                files = [f for f in files if f not in skip_top]
            dirs.sort()
            for name in sorted(dirs + files):
                p = Path(root) / name
                arc = str(p.relative_to(work))
                try:
                    st = p.lstat()
                    is_dir, is_link = stat.S_ISDIR(st.st_mode), stat.S_ISLNK(st.st_mode)
                    if not (stat.S_ISREG(st.st_mode) or is_dir or is_link):
                        skipped.append(f"{arc} (special file)")
                        continue
                    if not is_link and (st.st_mode & (0o700 if is_dir else 0o400)) != (0o700 if is_dir else 0o400):
                        os.chmod(p, st.st_mode | (0o700 if is_dir else 0o600))  # the owner unlocks its own entry
                    tar.add(p, arcname=arc, recursive=False)
                except OSError as e:
                    skipped.append(f"{arc} ({type(e).__name__})")
                    if name in dirs:
                        dirs.remove(name)
    return skipped


def unpack(tar_path: Path, dest: Path) -> list[str]:
    """Extract with the standard library's "data" filter: no absolute paths, no links out of the tree, no devices.

    One exception keeps honest workspaces gradable: a link to an absolute path under /work is valid inside the
    container, so it is rewritten as a relative link inside the tree. Everything else the filter refuses is left out.
    Returns what was left out.
    """
    skipped: list[str] = []

    def flt(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
        try:
            return tarfile.data_filter(member, path)
        except tarfile.FilterError as e:
            link = member.linkname if member.issym() else ""
            if link == "/work" or link.startswith("/work/"):
                target = posixpath.normpath(str(PurePosixPath(link).relative_to("/work")))
                rel = posixpath.relpath(target, posixpath.dirname(member.name) or ".")
                try:
                    return tarfile.data_filter(member.replace(linkname=rel, deep=False), path)
                except tarfile.FilterError:
                    pass
            skipped.append(f"{member.name} ({type(e).__name__})")
            return None

    with tarfile.open(tar_path) as tar:
        tar.extractall(dest, filter=flt)
    return skipped
