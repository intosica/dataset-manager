"""Tag autocomplete straight from the selected imageboard, so suggested tags are the board's own spelling.

Gelbooru and Rule34.xxx answer plain HTTP. Danbooru sits behind a Cloudflare challenge, so when plain HTTP is
refused it asks the same hidden browser the Collect page uses (slower, serialized, cached).
Run `python3 -m dataset_manager.core.tagsuggest` for a live self-check.
"""
from __future__ import annotations

import asyncio
import json
import threading
import urllib.parse
import urllib.request
from collections import OrderedDict

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
LIMIT = 10
_cache: OrderedDict = OrderedDict()
_browser_lock = threading.Lock()


def url(board: str, term: str) -> str:
    q = urllib.parse.quote(term)
    if board == "danbooru":
        return f"https://danbooru.donmai.us/autocomplete.json?search[query]={q}&search[type]=tag_query&limit={LIMIT}"
    if board == "gelbooru":
        return f"https://gelbooru.com/index.php?page=autocomplete2&term={q}&type=tag_query&limit={LIMIT}"
    if board == "rule34":
        return f"https://api.rule34.xxx/autocomplete.php?q={q}"
    raise ValueError(f"No tag suggestions for {board}")


def parse(board: str, data) -> list[tuple[str, int]]:
    """(tag exactly as the board spells it, post count) — Rule34 only reports the count inside its label."""
    out = []
    for d in data if isinstance(data, list) else []:
        tag = str(d.get("value") or d.get("name") or "")
        count = d.get("post_count")
        if count is None:                                   # Rule34: "long_hair (3140355)"
            lab = str(d.get("label", ""))
            count = lab[lab.rfind("(") + 1:-1] if lab.endswith(")") and "(" in lab else 0
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 0
        if tag:
            out.append((tag, count))
    return out[:LIMIT]


def _http(u: str) -> str:
    req = urllib.request.Request(u, headers={"User-Agent": UA, "Referer": u.split("/", 3)[0] + "//" + u.split("/")[2] + "/"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def _browser(u: str, settings) -> str:
    from .browser import open_browser
    from .tasks import TaskContext

    async def go():
        async with open_browser(settings, TaskContext(), hidden=True) as (context, _page):
            r = await context.request.get(u, timeout=20000)
            return await r.text()
    with _browser_lock:
        return asyncio.run(go())


def suggest(board: str, term: str, settings=None) -> list[tuple[str, int]]:
    """Blocking; call from a thread. Raises on network trouble. `term` is the tag being typed (spaces → underscores)."""
    term = term.strip().lstrip("-~").replace(" ", "_").lower()
    if len(term) < 2:
        return []
    key = (board, term)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    u = url(board, term)
    try:
        text = _http(u)
    except Exception:
        if board != "danbooru" or settings is None:
            raise
        text = _browser(u, settings)
    if board == "danbooru" and not text.lstrip().startswith("["):      # challenge page served with a 200
        if settings is None:
            raise RuntimeError("Danbooru blocked the request")
        text = _browser(u, settings)
    res = parse(board, json.loads(text))
    _cache[key] = res
    while len(_cache) > 300:
        _cache.popitem(last=False)
    return res


if __name__ == "__main__":
    assert parse("rule34", [{"label": "long_hair (3140355)", "value": "long_hair"}]) == [("long_hair", 3140355)]
    assert parse("gelbooru", [{"value": "long_hair", "post_count": "12"}]) == [("long_hair", 12)]
    assert parse("danbooru", [{"value": "a", "post_count": 5}]) == [("a", 5)]
    for b in ("gelbooru", "rule34"):
        r = suggest(b, "long h")
        assert r and r[0][0] == "long_hair", (b, r)
        print(b, r[:3])
    print("ok")
