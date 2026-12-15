"""MCP server: lets an AI agent drive Dataset Manager (library, tags, captions, aesthetic scoring, de-duplication, …).

Run:  python3 -m dataset_manager.mcp_server          (stdio)
Flatpak:  flatpak run --command=dataset-manager-mcp io.github.intosica.DatasetManager

Safety model
- every path must sit inside the library folder, a folder listed in Preferences → MCP, or $DATASET_MANAGER_MCP_ROOTS;
- "Read-only" in Preferences → MCP makes every changing tool refuse;
- tools that move/overwrite/delete many files need confirm=True; removal always goes to the desktop Trash;
- long work (scoring, tagging, upscaling, collecting…) runs as one background job: the tool waits `wait_seconds`,
  then returns a job id to poll with job_status / cancel with job_cancel.
"""
from __future__ import annotations

import collections
import os
import threading
import time
from dataclasses import asdict

from . import APP_ID, __version__

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:                                  # the GUI imports this module just to test for the package
    FastMCP = None

mcp = FastMCP("dataset-manager", instructions=(
    "Dataset Manager curates image-training datasets: a library of collections, each image with a .txt caption sidecar. "
    "Start with app_info and library_overview. Pass a collection NAME or an absolute path as `target`. "
    "Changing tools need confirm=True where noted; removal goes to the Trash. Long jobs return a job_id — poll job_status."
)) if FastMCP else None

TOOL_NAMES: list[str] = []


def tool(fn):
    TOOL_NAMES.append(fn.__name__)
    return mcp.tool()(fn) if mcp else fn


# ---------------------------------------------------------------- settings, roots, guards
def _settings():
    from .core.settings import Settings
    return Settings.load()


def _roots(s) -> list[str]:
    extra = [p for p in os.environ.get("DATASET_MANAGER_MCP_ROOTS", "").split(":") if p]
    return [os.path.realpath(p) for p in [s.library_path(), *s.mcp_roots, *extra] if p]


def _resolve(target: str, s=None) -> str:
    """A collection name, a relative path in the library, or an absolute path inside an allowed root."""
    s = s or _settings()
    if not target:
        return os.path.realpath(s.library_path())
    cand = target if os.path.isabs(target) else os.path.join(s.library_path(), target)
    real = os.path.realpath(os.path.expanduser(cand))
    if not any(real == r or real.startswith(r + os.sep) for r in _roots(s)):
        raise PermissionError(f"{target!r} is outside the library and the folders allowed in Preferences → MCP.")
    return real


def _writable(s) -> None:
    if s.mcp_read_only:
        raise PermissionError("MCP is read-only (Preferences → MCP). Ask the user to switch it off to allow changes.")


def _need_confirm(confirm: bool, what: str) -> None:
    if not confirm:
        raise ValueError(f"{what} Call again with confirm=True to proceed.")


def _images(target: str, s=None) -> list[str]:
    from .core import tagedit
    p = _resolve(target, s)
    return [p] if os.path.isfile(p) else tagedit.list_images(p)


# ---------------------------------------------------------------- background jobs
class Job:
    def __init__(self, name: str):
        self.id = f"{name}-{int(time.time())}"
        self.name, self.state, self.result, self.error = name, "running", None, ""
        self.logs: collections.deque = collections.deque(maxlen=200)
        self.done_n = self.total = 0
        self.text = ""
        self.started = time.time()
        from .core.tasks import TaskContext
        from .core.trash import move_to_trash
        self.ctx = TaskContext(log=self.logs.append, progress=self._progress, trash=move_to_trash)

    def _progress(self, done, total, text):
        self.done_n, self.total, self.text = done, total, text

    def info(self) -> dict:
        d = {"job_id": self.id, "name": self.name, "state": self.state,
             "progress": f"{self.done_n}/{self.total}" if self.total else "", "status": self.text,
             "seconds": round(time.time() - self.started), "log_tail": list(self.logs)[-8:]}
        if self.state in ("done", "cancelled"):
            d["result"] = self.result
        if self.error:
            d["error"] = self.error
        return d


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def _run_job(name: str, fn, wait_seconds: float = 20.0) -> dict:
    """fn(ctx) -> JSON-able result. One job at a time (models are big; GPU/RAM are shared)."""
    with _lock:
        busy = next((j for j in _jobs.values() if j.state == "running"), None)
        if busy:
            return {"error": f"Job {busy.id} ({busy.name}) is still running. Poll job_status or call job_cancel first."}
        job = Job(name)
        _jobs[job.id] = job

    def go():
        try:
            job.result = fn(job.ctx)
            job.state = "cancelled" if job.ctx.cancelled else "done"
        except Exception as exc:                       # noqa: BLE001 — reported to the agent
            job.state, job.error = "failed", f"{type(exc).__name__}: {exc}"
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(max(0.0, wait_seconds))
    return job.info()


# ---------------------------------------------------------------- overview
@tool
def app_info() -> dict:
    """Version, library folder, allowed roots, read-only flag, which optional features/models are installed."""
    from .core import capabilities, models, textllm
    from .core.upscaler import get_upscaler
    s = _settings()
    try:
        up = bool(get_upscaler().available)
    except Exception:                                  # noqa: BLE001
        up = False
    return {"app": APP_ID, "version": __version__, "library": s.library_path(), "allowed_roots": _roots(s),
            "read_only": s.mcp_read_only, "tagger": s.tagger, "tag_threshold": s.tag_threshold,
            "capabilities": [{"module": c["module"], "installed": c["ok"], "what": c["what"]}
                             for c in capabilities.report()],
            "models": {"hydra": bool(models.find_hydra(s)), "wd": bool(models.find_wd(s)),
                       "joycaption": bool(models.find_joycaption(s)), "text_llm": bool(textllm.available()),
                       "upscaler": up},
            "aesthetic_scoring": capabilities.has("aesthetic_predictor_v2_5")}


@tool
def library_overview() -> list[dict]:
    """Every collection with image count, landscape/portrait/square counts (by real pixel size), low-quality count, size."""
    from .core import library
    return [{"name": c.name, "path": c.path, "images": c.total, "landscape": c.landscape, "portrait": c.portrait,
             "square": c.square, "low_quality": c.low_quality, "megabytes": round(c.size / 1048576, 1)}
            for c in library.library_stats(_settings().library_path())]


@tool
def list_images(target: str = "", view: str = "All", sort: str = "Name A–Z", limit: int = 50, offset: int = 0) -> dict:
    """List images in a collection. view: All | Landscape | Portrait | Square | Low quality.
    sort: Name A–Z | Newest first | Oldest first | Largest first | Random."""
    from .core import library
    files = library.preview_files(_resolve(target), view, 10 ** 9 if sort != "Random" else limit + offset, sort)
    return {"total": len(files), "offset": offset, "images": files[offset:offset + limit]}


@tool
def image_info(path: str) -> dict:
    """Pixel size, orientation, file size and caption of one image."""
    from .core import library, tagedit
    p = _resolve(path)
    dims = library.image_dims([p])
    wh = dims.get(p)
    tags, para = tagedit.read_caption(p)
    return {"path": p, "width": wh[0] if wh else None, "height": wh[1] if wh else None,
            "orientation": library.orientation_of(p, dims), "bytes": os.path.getsize(p),
            "caption": tagedit.join_caption(tags, para), "tags": tags, "paragraph_caption": para}


# ---------------------------------------------------------------- tags / captions
@tool
def get_captions(target: str, limit: int = 100, offset: int = 0, missing_only: bool = False) -> dict:
    """Captions of the images in a collection/folder. missing_only lists only images without a caption."""
    from .core import tagedit
    rows = [(f, tagedit.read_caption(f)) for f in _images(target)]
    if missing_only:
        rows = [r for r in rows if not r[1][0]]
    return {"total": len(rows), "items": [{"path": f, "caption": tagedit.join_caption(t, p)}
                                           for f, (t, p) in rows[offset:offset + limit]]}


@tool
def search_by_tags(target: str, query: str, limit: int = 100) -> dict:
    """Find images whose caption matches. query: comma-separated terms; prefix '-' to exclude, e.g. '1girl, -text'."""
    from .core import tagedit
    cap = tagedit.load(_resolve(target))
    hits = [f for f, (t, _p) in cap.items() if tagedit.matches(t, query)]
    return {"matches": len(hits), "of": len(cap), "images": hits[:limit]}


@tool
def tag_stats(target: str, top: int = 60) -> dict:
    """Most frequent tags in a collection, plus how many images have no caption."""
    from .core import tagedit
    cap = tagedit.load(_resolve(target))
    c = tagedit.counts({f: t for f, (t, _p) in cap.items()}, list(cap))
    return {"images": len(cap), "uncaptioned": sum(1 for t, _p in cap.values() if not t),
            "top_tags": c.most_common(top)}


@tool
def edit_tags(target: str, add: list[str] | None = None, remove: list[str] | None = None, replace_find: str = "",
              replace_with: str = "", at_start: bool = False, only_matching: str = "", dry_run: bool = True) -> dict:
    """Batch-edit tags in every caption under `target`. add / remove / replace (whole tag). only_matching restricts to
    images matching a search_by_tags query. dry_run=True (default) changes nothing and reports the effect."""
    from .core import tagedit
    s = _settings()
    if not dry_run:
        _writable(s)
    changed = {}
    for f, (tags, para) in tagedit.load(_resolve(target, s)).items():
        if only_matching and not tagedit.matches(tags, only_matching):
            continue
        new = list(tags)
        if remove:
            new = tagedit.remove(new, remove)
        if replace_find:
            new = tagedit.replace(new, replace_find, replace_with)
        if add:
            new = tagedit.add(new, add, at_start)
        if new != tags:
            changed[f] = (new, para)
    if not dry_run:
        for f, (new, para) in changed.items():
            tagedit.write_caption(f, new, para)
    return {"dry_run": dry_run, "images_changed": len(changed), "examples": list(changed)[:5]}


@tool
def set_caption(path: str, caption: str) -> dict:
    """Overwrite one image's caption sidecar (.txt) with the given text."""
    from .core import tagedit
    s = _settings()
    _writable(s)
    p = _resolve(path, s)
    tags, para = tagedit.split_caption(caption)
    tagedit.write_caption(p, tags, para)
    return {"path": p, "caption": tagedit.join_caption(tags, para)}


@tool
def auto_tag(target: str, mode: str = "append", tagger: str = "", threshold: float = -1.0,
             florence_task: str = "", wait_seconds: float = 20) -> dict:
    """Tag images with the AI tagger (hydra | wd | florence:<folder>, see florence_models; default = Preferences).
    mode: append | prepend | replace | skip (skip = only uncaptioned images). Florence tasks caption | detailed | more
    write a sentence placed first (prepend) or last (append), split from the tags by the break (|||); dense | ocr give
    tags. Runs as a job; writes captions."""
    s = _settings()
    _writable(s)
    files = _images(target, s)
    key = tagger or s.tagger
    if threshold >= 0:
        s.tag_threshold = threshold
    if florence_task:
        s.florence_task = florence_task

    def job(ctx):
        from .core import taggers, tagedit
        old = {f: tagedit.read_caption(f) for f in files}
        res = taggers.tag_files(key, s, [f for f in files if mode != "skip" or not old[f][0]], ctx)
        n = 0
        nl = key.startswith("florence:") and s.florence_task in taggers.FLORENCE_NL
        for f, tags in res.items():
            if nl:
                new = tagedit.merge_nl(list(old[f][0]), next(iter(tags), ""), "append" if mode in ("append", "merge") else mode,
                                       s.caption_break)
            else:
                new = tagedit.merge(list(old[f][0]), list(tags), "merge" if mode == "append" else mode)
            if new is not None and new != old[f][0]:
                tagedit.write_caption(f, new, old[f][1])
                n += 1
        taggers.unload()
        return {"tagged": len(res), "captions_changed": n, "tagger": key}
    return _run_job("auto_tag", job, wait_seconds)


@tool
def florence_models() -> dict:
    """Florence-2 models found on this computer (ComfyUI models/LLM, its extra_model_paths.yaml, HF cache). Pass
    `florence:<path>` as auto_tag's tagger. Tasks: caption | detailed | more | dense | ocr."""
    from .core import models, taggers
    return {"models": [{"name": m.name, "tagger": f"florence:{m.path}"} for m in models.find_florence_models(_settings())],
            "tasks": [k for k, _p, _l in taggers.FLORENCE_TASKS]}


@tool
def joycaption(target: str, only_missing: bool = True, replace: bool = False, wait_seconds: float = 20) -> dict:
    """Write natural-language captions with JoyCaption (type/length/extras come from Preferences). With replace=False the text is added to an existing
    caption, split from the tags by the break (|||). Runs as a job."""
    s = _settings()
    _writable(s)
    files = _images(target, s)

    def job(ctx):
        from .core import joycaption as jc, tagedit
        out = jc.caption_files(s, [f for f in files if not only_missing or not tagedit.read_caption(f)[0]], ctx, None)
        for f, text in out.items():
            old = tagedit.read_caption(f)[0]
            new = tagedit.merge_nl(old, text, "replace" if replace else "append" if old else "replace", s.caption_break)
            tagedit.write_caption(f, new or old)
        jc.unload()
        return {"captioned": len(out)}
    return _run_job("joycaption", job, wait_seconds)


@tool
def rewrite_caption(path: str, task: str = "paragraphs") -> dict:
    """Rewrite one caption with the local text model. task: paragraphs | tidy. Returns text; set_caption saves it."""
    from .core import tagedit, textllm
    s = _settings()
    if not textllm.available():
        raise RuntimeError("No local text model available (Preferences → Models).")
    text = tagedit.join_caption(*tagedit.read_caption(_resolve(path, s)))
    return {"rewritten": textllm.rewrite(s, text, task)}


# ---------------------------------------------------------------- aesthetics / quality
@tool
def aesthetic_score(target: str, lowest: int = 10, highest: int = 10, wait_seconds: float = 25) -> dict:
    """Score images 1–10 with aesthetic-predictor-v2.5 (cached per file, so re-runs are instant). Returns the
    distribution (mean, median, percentiles) plus the lowest/highest images. Read-only; runs as a job."""
    files = _images(target)

    def job(ctx):
        from .core import aesthetic_score as a
        sc = a.score_files(files, ctx)
        v = sorted(sc.values())
        if not v:
            return {"scored": 0}
        pct = lambda q: round(v[min(len(v) - 1, int(q * len(v)))], 2)       # noqa: E731
        rank = sorted(sc.items(), key=lambda kv: kv[1])
        return {"scored": len(v), "mean": round(sum(v) / len(v), 2), "median": pct(.5), "p10": pct(.1), "p90": pct(.9),
                "min": round(v[0], 2), "max": round(v[-1], 2),
                "lowest": [{"path": f, "score": round(x, 2)} for f, x in rank[:lowest]],
                "highest": [{"path": f, "score": round(x, 2)} for f, x in rank[::-1][:highest]]}
    return _run_job("aesthetic_score", job, wait_seconds)


@tool
def aesthetic_cull(target: str, threshold: float = 5.0, action: str = "list", move_to: str = "",
                   confirm: bool = False, wait_seconds: float = 25) -> dict:
    """Act on images scoring below `threshold`. action: list (default, changes nothing) | trash | move (to the
    `low_quality` folder of the collection, or `move_to`). trash/move need confirm=True. Captions travel with images."""
    s = _settings()
    root = _resolve(target, s)
    files = _images(target, s)
    if action not in ("list", "trash", "move"):
        raise ValueError("action must be list, trash or move")
    if action != "list":
        _writable(s)
        _need_confirm(confirm, f"This would {action} every image below {threshold}.")
    dest = _resolve(move_to, s) if move_to else os.path.join(root if os.path.isdir(root) else os.path.dirname(root), "low_quality")

    def job(ctx):
        import shutil
        from .core import aesthetic_score as a
        from .core.tagedit import sidecar
        sc = a.score_files(files, ctx)
        low = sorted(((f, x) for f, x in sc.items() if x < threshold), key=lambda kv: kv[1])
        done = 0
        for f, _x in (low if action != "list" else []):
            parts = [f] + ([sidecar(f)] if os.path.isfile(sidecar(f)) else [])
            if action == "trash":
                done += all([bool(ctx.trash and ctx.trash(p)) for p in parts])
            else:
                os.makedirs(dest, exist_ok=True)
                for p in parts:
                    shutil.move(p, os.path.join(dest, os.path.basename(p)))
                done += 1
        return {"below_threshold": len(low), "of": len(sc), "acted_on": done, "action": action,
                "worst": [{"path": f, "score": round(x, 2)} for f, x in low[:15]]}
    return _run_job("aesthetic_cull", job, wait_seconds)


@tool
def detect_low_quality(target: str, strictness: float = 0.45, wait_seconds: float = 25) -> dict:
    """Flag low-quality images with the CAFE aesthetic classifier (read-only; returns the list). Runs as a job."""
    files = _images(target)

    def job(ctx):
        from PIL import Image
        from .core.aesthetics import detector
        bad = []
        for i, f in enumerate(files):
            if ctx.cancelled:
                break
            ctx.progress(i, len(files), f"Checking {i + 1}/{len(files)}")
            try:
                with Image.open(f) as im:
                    if detector.is_low_quality(im.convert("RGB"), strictness):
                        bad.append(f)
            except Exception as exc:                  # noqa: BLE001
                ctx.log(f"{os.path.basename(f)}: {exc}")
        return {"checked": len(files), "low_quality": len(bad), "images": bad[:200]}
    return _run_job("detect_low_quality", job, wait_seconds)


# ---------------------------------------------------------------- duplicates / orphans / trash
@tool
def find_duplicates(target: str = "", threshold: int = 6, scope: str = "library", wait_seconds: float = 25) -> dict:
    """Perceptual-hash duplicate scan (read-only). threshold 0–64 (lower = stricter). scope: library | collection.
    Returns groups: the keeper plus duplicates to remove. Use remove_duplicates to act."""
    base = _resolve(target)

    def job(ctx):
        from .core.duplicates import scan_duplicates
        groups = scan_duplicates(base, threshold, scope, ctx)
        return {"groups": len(groups), "duplicates": sum(len(g.duplicates) for g in groups),
                "reclaimable_mb": round(sum(g.reclaimable for g in groups) / 1048576, 1),
                "sample": [{"keeper": g.keeper["path"], "duplicates": [d["path"] for d in g.duplicates]}
                           for g in groups[:25]]}
    return _run_job("find_duplicates", job, wait_seconds)


@tool
def remove_duplicates(target: str = "", threshold: int = 6, scope: str = "library", confirm: bool = False,
                      wait_seconds: float = 25) -> dict:
    """Scan then move duplicates to the Trash, keeping the best of each group. Needs confirm=True."""
    s = _settings()
    _writable(s)
    _need_confirm(confirm, "This sends duplicate images to the Trash.")
    base = _resolve(target, s)

    def job(ctx):
        from .core.duplicates import apply_removals, scan_duplicates
        groups = scan_duplicates(base, threshold, scope, ctx)
        r = apply_removals([(g.keeper["path"], [d["path"] for d in g.duplicates]) for g in groups], "trash", ctx)
        return {"groups": len(groups), "removed": r.removed, "freed_mb": round(r.freed / 1048576, 1), "failed": r.failed}
    return _run_job("remove_duplicates", job, wait_seconds)


@tool
def find_orphans(target: str = "") -> dict:
    """Images without a caption file, and caption files without an image."""
    from .core.organizer import find_orphans as fo
    o = fo(_resolve(target))
    return {"count": len(o), "files": o[:300]}


@tool
def purge_orphans(target: str = "", confirm: bool = False) -> dict:
    """Move orphan images/captions (see find_orphans) to the Trash. Needs confirm=True."""
    s = _settings()
    _writable(s)
    _need_confirm(confirm, "This sends orphan files to the Trash.")
    from .core.organizer import purge_orphans as po
    from .core.tasks import TaskContext
    from .core.trash import move_to_trash
    return {"purged": po(_resolve(target, s), TaskContext(trash=move_to_trash))}


@tool
def trash_images(paths: list[str], confirm: bool = False) -> dict:
    """Move specific images (and their captions) to the Trash. Needs confirm=True."""
    s = _settings()
    _writable(s)
    _need_confirm(confirm, f"This sends {len(paths)} image(s) to the Trash.")
    from .core.tagedit import sidecar
    from .core.trash import move_to_trash
    n = 0
    for p in [_resolve(x, s) for x in paths]:
        n += bool(move_to_trash(p))
        if os.path.isfile(sidecar(p)):
            move_to_trash(sidecar(p))
    return {"trashed": n, "requested": len(paths)}


# ---------------------------------------------------------------- organise / upscale
@tool
def organize_collection(target: str, sort_by_orientation: bool = True, clean_filenames: bool = True,
                        convert_to_jpg: bool = False, resize: bool = False, target_dim: int = 1024,
                        direction: str = "both", snap_to_64: bool = True, remove_dupes: bool = False,
                        duplicate_threshold: int = 6, flag_low_quality: bool = False, low_quality_strictness: float = 0.45,
                        purge_orphan_files: bool = False, confirm: bool = False, wait_seconds: float = 25) -> dict:
    """The Library → Organize pass: sort into Landscape/Portrait/Square, clean file names, convert to JPG, resize,
    de-duplicate, flag low quality, purge orphans. Rewrites/moves files: needs confirm=True."""
    s = _settings()
    _writable(s)
    _need_confirm(confirm, "Organize renames, moves and may re-encode files in place.")
    base = _resolve(target, s)
    from .core.organizer import OrganizeOptions
    o = OrganizeOptions(purge_orphans=purge_orphan_files, remove_duplicates=remove_dupes,
                        duplicate_threshold=duplicate_threshold, detect_low_quality=flag_low_quality,
                        low_quality_strictness=low_quality_strictness, sort_by_orientation=sort_by_orientation,
                        clean_filenames=clean_filenames, convert_to_jpg=convert_to_jpg, resize=resize,
                        target_dim=target_dim, direction=direction, snap_to_64=snap_to_64, caption_mode="off")

    def job(ctx):
        from .core.organizer import organize_library
        return organize_library(base, o, ctx)
    return _run_job("organize", job, wait_seconds)


@tool
def upscale_collection(target: str, target_dim: int = 1024, preserve_originals: bool = True, confirm: bool = False,
                       wait_seconds: float = 25) -> dict:
    """Upscale/resize every image in a folder to `target_dim` (longest side, snapped to 64) with the configured
    upscale model. preserve_originals keeps copies in original_images/. Overwrites files: needs confirm=True."""
    s = _settings()
    _writable(s)
    _need_confirm(confirm, "Upscaling overwrites the images in place.")
    folder = _resolve(target, s)

    def job(ctx):
        from .core.upscaler import upscale_folder
        return upscale_folder(folder, ctx, target_dim, s.snap_to_64, preserve_originals)
    return _run_job("upscale", job, wait_seconds)


# ---------------------------------------------------------------- collecting
@tool
def list_sources() -> dict:
    """Where images can be collected from: search engines, imageboards, card-art galleries."""
    from .core import sources
    return {"sources": [{"key": k, "label": lab, "takes_artist_name": a}
                        for k, lab, a in sources.visible_sources(_settings().mature_content)]}


@tool
def collect_images(source: str, query: str, collection_name: str = "", limit: int = 50, min_aesthetic: float = 0.0,
                   min_side: int = 256, skip_duplicates: bool = True, sort_by_orientation: bool = True,
                   board_negative: str = "", board_min_score: int = 0, board_rating: str = "", board_sort: str = "new",
                   wait_seconds: float = 25) -> dict:
    """Download images into a new/existing library collection. source: one of list_sources (Bing, DuckDuckGo, …,
    danbooru, gelbooru, rule34, ygoprodeck, ArtofMTG, MTG Nexus). min_aesthetic>0 drops images scoring below it.
    For imageboards `query` is the positive tags (board_* options apply). Runs as a job."""
    s = _settings()
    _writable(s)
    from .core import sources
    from .core.aesthetic_score import AestheticSpec
    from .core.collector import CollectOptions
    from .core.sink import SinkOptions
    opts = CollectOptions(source=source, query=query, collection_name=collection_name, limit=limit,
                          parallel=s.parallel_downloads, aesthetic=AestheticSpec(min_aesthetic > 0, min_aesthetic or 5.5),
                          sink=SinkOptions(min_side=min_side, skip_duplicates=skip_duplicates,
                                           duplicate_threshold=s.duplicate_threshold,
                                           sort_by_orientation=sort_by_orientation))

    def job(ctx):
        from .core import collector
        if source not in sources.BOARD_KEYS:
            return collector.run_collection(opts, s, ctx)
        from .core.sink import ImageSink
        from .core.sources import boards
        tag, folder = collector.derive_names(query, collection_name)
        if opts.aesthetic.enabled:
            from .core.aesthetic_score import AestheticFilter
            opts.sink.aesthetic = AestheticFilter(opts.aesthetic, ctx)
        q = boards.BoardQuery(source, query, board_negative, board_min_score, board_rating, board_sort, limit)
        sink = ImageSink(os.path.join(s.library_path(), folder), tag, opts.sink)
        sink.prepare()
        try:
            off, posts = 0, []
            while off is not None and (not limit or len(posts) < limit) and not ctx.cancelled:
                page = boards.search_page(q, off, s, ctx, thumbs=False)
                posts += page.results
                off = page.next_offset if page.results else None
            boards.save_all(q, posts, sink, s, ctx, opts.sink.write_captions, limit)
        finally:
            sink.flush()
        return {"collection": folder, "summary": sink.summary()}
    return _run_job("collect", job, wait_seconds)


# ---------------------------------------------------------------- sessions / settings / jobs
@tool
def list_sessions() -> list[dict]:
    """The saved Collect sessions (search presets) from the app's sidebar."""
    from .core.sessions import SessionStore
    return [{"id": n.id, "name": n.name, "params": n.params} for n in SessionStore().walk() if n.kind == "session"]


_SETTABLE = {"tagger", "tag_threshold", "target_dim", "scale_direction", "snap_to_64", "duplicate_threshold",
             "min_image_side", "parallel_downloads", "good_quality_tags", "low_quality_tags", "extra_tags",
             "joy_caption_type", "joy_caption_length", "joy_name", "joy_temperature", "joy_max_tokens",
             "upscale_model", "upscale_preserve_originals", "mature_content"}


@tool
def get_settings() -> dict:
    """The app's settings (the ones an agent may change are listed under `changeable`)."""
    return {"settings": asdict(_settings()), "changeable": sorted(_SETTABLE)}


@tool
def update_settings(changes: dict) -> dict:
    """Change whitelisted settings (see get_settings → changeable), e.g. {"tagger": "wd", "tag_threshold": 0.35}."""
    s = _settings()
    _writable(s)
    bad = [k for k in changes if k not in _SETTABLE]
    if bad:
        raise ValueError(f"Not changeable via MCP: {bad}")
    for k, v in changes.items():
        setattr(s, k, v)
    s.save()
    return {"updated": {k: getattr(s, k) for k in changes}}


@tool
def job_status(job_id: str = "") -> dict:
    """Progress/result of a background job (latest job if job_id is empty)."""
    j = _jobs.get(job_id) if job_id else (max(_jobs.values(), key=lambda x: x.started) if _jobs else None)
    return j.info() if j else {"error": "no such job"}


@tool
def job_cancel(job_id: str = "") -> dict:
    """Ask the running job to stop (it finishes the current image first)."""
    j = _jobs.get(job_id) if job_id else next((x for x in _jobs.values() if x.state == "running"), None)
    if not j:
        return {"error": "no running job"}
    j.ctx.cancel()
    return {"cancelling": j.id}


def main() -> None:
    if mcp is None:
        raise SystemExit("The 'mcp' package is missing: pip install 'mcp<2'  (or Preferences → System → Install)")
    from .core import models, pkgs
    s = _settings()
    pkgs.activate(s)
    models.apply_cache_env(s)
    mcp.run()


if __name__ == "__main__":
    main()
