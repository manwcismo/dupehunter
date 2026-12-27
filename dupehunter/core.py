"""Core logic: scan, group by size, hash same-size files, plan actions."""
from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

CHUNK = 1024 * 1024  # 1 MiB
SAMPLE = 64 * 1024   # head/tail sample size for quick pre-hash


@dataclass
class FileInfo:
    path: Path
    size: int
    mtime: float


@dataclass
class DupGroup:
    digest: str
    size: int
    files: list[FileInfo] = field(default_factory=list)

    @property
    def reclaimable(self) -> int:
        """Bytes freed if one copy is kept."""
        return self.size * max(0, len(self.files) - 1)


def _excluded(name: str, patterns: list[str]) -> bool:
    return any(p == name or fnmatch.fnmatch(name, p) for p in patterns)


def iter_files(roots, min_size=0, exclude=(), follow_symlinks=False,
               on_error=None):
    """Yield FileInfo for regular files under roots (recursive).

    ``on_error(path, exception)``, if given, is called for entries
    that cannot be read (permission errors, vanished files, ...) so
    callers can warn instead of silently under-reporting.
    """
    exclude = list(exclude or ())
    seen_real = set()  # avoid double-counting same inode via overlapping roots / symlinks
    seen_dirs = set()  # visited directory inodes (symlink-cycle guard)
    for root in roots:
        root = Path(root)
        if root.is_file() or (root.is_symlink() and follow_symlinks and root.is_file()):
            candidates = [root]
            for p in candidates:
                try:
                    st = p.stat()
                except OSError as exc:
                    if on_error:
                        on_error(p, exc)
                    continue
                if st.st_size < min_size:
                    continue
                key = (st.st_dev, st.st_ino)
                if key in seen_real:
                    continue
                seen_real.add(key)
                yield FileInfo(p, st.st_size, st.st_mtime)
            continue
        if follow_symlinks:
            # Guard against symlink cycles (a/loop -> a): without this,
            # os.walk(followlinks=True) descends forever.
            try:
                root_st = root.stat()
            except OSError as exc:
                if on_error:
                    on_error(root, exc)
                continue
            root_key = (root_st.st_dev, root_st.st_ino)
            if root_key in seen_dirs:
                continue
            seen_dirs.add(root_key)
        def _walk_error(exc, _root=root):
            if on_error:
                on_error(Path(exc.filename) if exc.filename else _root, exc)
        for dirpath, dirnames, filenames in os.walk(
                root, followlinks=follow_symlinks, onerror=_walk_error):
            # prune excluded dirs (by name or glob) and symlinked dirs when not following
            kept = []
            for d in dirnames:
                if _excluded(d, exclude):
                    continue
                full = Path(dirpath) / d
                if full.is_symlink() and not follow_symlinks:
                    continue
                if follow_symlinks:
                    try:
                        dst = full.stat()
                    except OSError as exc:
                        if on_error:
                            on_error(full, exc)
                        continue
                    dkey = (dst.st_dev, dst.st_ino)
                    if dkey in seen_dirs:
                        continue  # already visited (cycle or alias)
                    seen_dirs.add(dkey)
                kept.append(d)
            dirnames[:] = kept
            for name in filenames:
                if _excluded(name, exclude):
                    continue
                p = Path(dirpath) / name
                if p.is_symlink() and not follow_symlinks:
                    continue
                try:
                    st = p.stat()
                except OSError as exc:
                    if on_error:
                        on_error(p, exc)
                    continue
                if not p.is_file():
                    continue
                if st.st_size < min_size:
                    continue
                key = (st.st_dev, st.st_ino)
                if key in seen_real:
                    continue
                seen_real.add(key)
                yield FileInfo(p, st.st_size, st.st_mtime)


def sample_hash(path: Path, size: int) -> str:
    """Hash of head+tail samples (whole file if small). Fast pre-filter only."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if size <= SAMPLE * 2:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                h.update(chunk)
        else:
            h.update(f.read(SAMPLE))
            f.seek(size - SAMPLE)
            h.update(f.read(SAMPLE))
    return h.hexdigest()


def full_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def find_duplicates(roots, min_size=0, exclude=(), follow_symlinks=False,
                    on_error=None):
    """Return list[DupGroup] sorted by reclaimable desc, then digest.

    Strategy: group by size -> sample hash -> full SHA-256.
    Only files identical in full hash are reported as duplicates.
    """
    by_size: dict[int, list[FileInfo]] = {}
    for info in iter_files(roots, min_size=min_size, exclude=exclude,
                           follow_symlinks=follow_symlinks,
                           on_error=on_error):
        by_size.setdefault(info.size, []).append(info)

    groups: list[DupGroup] = []
    for size, files in by_size.items():
        if len(files) < 2:
            continue
        # sample pre-filter (skip for tiny files where sample == full content anyway)
        by_sample: dict[str, list[FileInfo]] = {}
        for info in files:
            try:
                digest = sample_hash(info.path, info.size)
            except OSError as exc:
                if on_error:
                    on_error(info.path, exc)
                continue
            by_sample.setdefault(digest, []).append(info)
        for sample_files in by_sample.values():
            if len(sample_files) < 2:
                continue
            by_full: dict[str, list[FileInfo]] = {}
            for info in sample_files:
                # For small files sample already covered all bytes; still compute
                # full hash so reported digest is the true SHA-256.
                try:
                    digest = full_hash(info.path)
                except OSError as exc:
                    if on_error:
                        on_error(info.path, exc)
                    continue
                by_full.setdefault(digest, []).append(info)
            for digest, dup_files in by_full.items():
                if len(dup_files) >= 2:
                    dup_files.sort(key=lambda x: str(x.path))
                    groups.append(DupGroup(digest=digest, size=size, files=dup_files))
    groups.sort(key=lambda g: (-g.reclaimable, g.digest))
    return groups


def choose_keeper(files: list[FileInfo], keep: str = "oldest") -> FileInfo:
    if keep == "oldest":
        return min(files, key=lambda f: (f.mtime, str(f.path)))
    if keep == "newest":
        return max(files, key=lambda f: (f.mtime, str(f.path)))
    if keep == "shortest-path":
        return min(files, key=lambda f: (len(str(f.path)), str(f.path)))
    raise ValueError(f"unknown keep policy: {keep!r}")


def plan_actions(groups, keep="oldest"):
    """Return list of (group, keeper, [extras]) tuples."""
    plan = []
    for g in groups:
        keeper = choose_keeper(g.files, keep)
        extras = [f for f in g.files if f is not keeper]
        plan.append((g, keeper, extras))
    return plan


def _unique_dest(dest: Path) -> Path:
    """Return dest, or dest with ' (1)', ' (2)', ... suffix if it exists. Never overwrite."""
    if not dest.exists() and not dest.is_symlink():
        return dest
    stem, suffix = dest.stem, dest.suffix
    parent = dest.parent
    i = 1
    while True:
        cand = parent / f"{stem} ({i}){suffix}"
        if not cand.exists() and not cand.is_symlink():
            return cand
        i += 1


def trash_destination(trash_dir: Path, src: Path, roots) -> Path:
    """Map src into trash_dir preserving path relative to its scan root if possible,
    otherwise preserving the absolute path tail. Never returns an existing path."""
    src_abs = src.absolute()
    rel = None
    for root in roots:
        root_abs = Path(root).absolute()
        try:
            rel = src_abs.relative_to(root_abs)
            break
        except ValueError:
            continue
    if rel is None:
        # strip leading '/' / drive so it nests under trash_dir
        rel = Path(*src_abs.parts[1:]) if len(src_abs.parts) > 1 else Path(src_abs.name)
    if str(rel) in ("", "."):
        # src was passed as an explicit file root, so it is its own
        # relative path; keep just the filename inside the trash dir
        # (otherwise the destination would be the trash dir itself).
        rel = Path(src_abs.name)
    dest = Path(trash_dir) / rel
    return _unique_dest(dest)


def move_to_trash(src: Path, trash_dir: Path, roots) -> Path:
    dest = trash_destination(trash_dir, src, roots)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # shutil.move would overwrite on some platforms if dest existed; we ensured it doesn't.
    shutil.move(str(src), str(dest))
    return dest


def human_size(n: int) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    v = float(n)
    for u in units:
        if v < 1024 or u == units[-1]:
            return f"{v:.0f} {u}" if u == "B" else f"{v:.2f} {u}"
        v /= 1024
    return f"{n} B"
