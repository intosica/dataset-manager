"""Read-only library queries: per-collection statistics and preview file lists."""
from __future__ import annotations

import os
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .duplicates import open_cache
from .tasks import TaskContext
from .utils import LOW_QUALITY_DIRS, ORIENTATION_DIRS, collection_dirs, has_part, iter_images, orientation

SORTS = ["Random", "Name A–Z", "Newest first", "Oldest first", "Largest first"]


def _stat(path: str, fn) -> float:
    try:
        return fn(path)
    except OSError:
        return 0


def _read_dims(path: str):
    try:
        st = os.stat(path)
        with Image.open(path) as im:               # header only, no pixel decode
            return path, st.st_size, st.st_mtime_ns, im.size[0], im.size[1]
    except Exception:
        return None


def image_dims(files: list[str]) -> dict[str, tuple[int, int]]:
    """{path: (w, h)} read from the image headers, remembered in the shared sqlite cache (path, size, mtime)."""
    db, out, todo = open_cache(), {}, []
    with db.lock:
        db.conn.execute("CREATE TABLE IF NOT EXISTS dims (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, w INTEGER, h INTEGER)")
        for f in files:
            try:
                st = os.stat(f)
            except OSError:
                continue
            row = db.conn.execute("SELECT w,h FROM dims WHERE path=? AND size=? AND mtime_ns=?",
                                  (f, st.st_size, st.st_mtime_ns)).fetchone()
            if row:
                out[f] = (row[0], row[1])
            else:
                todo.append(f)
    if todo:
        with ThreadPoolExecutor(8) as ex:
            new = [r for r in ex.map(_read_dims, todo) if r]
        with db.lock:
            db.conn.executemany("INSERT OR REPLACE INTO dims VALUES (?,?,?,?,?)", new)
            db.conn.commit()
        out.update({r[0]: (r[3], r[4]) for r in new})
    return out


def orientation_of(path: str, dims: dict | None = None) -> str:
    """Landscape | Portrait | Square from the real pixel size (the folder name is ignored). '' if unreadable."""
    wh = (dims or image_dims([path])).get(path)
    return orientation(*wh) if wh else ""


@dataclass
class CollectionStats:
    name: str
    path: str
    total: int = 0
    landscape: int = 0
    portrait: int = 0
    square: int = 0
    low_quality: int = 0
    size: int = 0


def library_stats(base: str, ctx: TaskContext | None = None) -> list[CollectionStats]:
    rows = []
    if not os.path.isdir(base):
        return rows
    for path, _tag in collection_dirs(base):
        s = CollectionStats(os.path.basename(path.rstrip("/")) or path, path)
        files = list(iter_images(path))
        dims = image_dims(files)
        for f in files:
            parts = {x.lower() for x in Path(f).relative_to(path).parts[:-1]}
            s.total += 1
            o = orientation_of(f, dims)               # counted by pixel size, wherever the file sits
            s.landscape += o == "Landscape"
            s.portrait += o == "Portrait"
            s.square += o == "Square"
            s.low_quality += bool(parts & LOW_QUALITY_DIRS)
            try:
                s.size += os.path.getsize(f)
            except OSError:
                pass
        rows.append(s)
        if ctx and ctx.cancelled:
            break
    return rows


def preview_files(collection_path: str, view: str = "All", limit: int = 60, sort: str = "Random") -> list[str]:
    """view: All | Landscape | Portrait | Square | Low quality · sort: one of SORTS"""
    files = list(iter_images(collection_path))
    if view == "Low quality":
        files = [f for f in files if has_part(f, LOW_QUALITY_DIRS)]
    elif view in ORIENTATION_DIRS:
        dims = image_dims(files)
        files = [f for f in files if orientation_of(f, dims) == view and not has_part(f, LOW_QUALITY_DIRS)]
    if sort == "Name A–Z":
        key = lambda p: (os.path.basename(p).lower(), p)
    elif sort == "Newest first":
        key = lambda p: (-_stat(p, os.path.getmtime), p)
    elif sort == "Oldest first":
        key = lambda p: (_stat(p, os.path.getmtime), p)
    elif sort == "Largest first":
        key = lambda p: (-_stat(p, os.path.getsize), p)
    else:
        return random.sample(files, min(limit, len(files)))
    return sorted(files, key=key)[:limit]
