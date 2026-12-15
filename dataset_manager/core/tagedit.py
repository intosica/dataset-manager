"""Caption-sidecar editing for the Tag Editor: load, filter, batch edit, save. Pure Python, no GTK."""
from __future__ import annotations

import os
import re
from collections import Counter

from .captions import split_tags
from .utils import IMAGE_EXTS


def sidecar(image: str) -> str:
    return os.path.splitext(image)[0] + ".txt"


def list_images(folder: str, recursive: bool = True) -> list[str]:
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        out += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith(IMAGE_EXTS)]
        if not recursive:
            break
    return out


# The break between natural language and tags: "A man in a cage. ||| 1boy, cage, ..." (sd-scripts `keep_tokens_separator`;
# Anima-TrainFlow uses "|||"). It sits in the part list as its own element so the sides stay intact.
SEP = "|||"
_BREAK = re.compile(r"\s*\|{2,3}\s*")


def is_nl(part: str) -> bool:
    """Prose rather than a tag: a sentence of several words."""
    return len(part.split()) >= 6


def configure(settings) -> None:
    global SEP
    SEP = (getattr(settings, "caption_break_text", "") or "|||").strip() or "|||"


def split_caption(text: str) -> tuple[list[str], bool]:
    """The caption's parts, plus whether it is prose split into paragraphs (a blank line between them).

    Paragraph captions keep their commas: splitting them into tags would squeeze the prose back onto one line.
    """
    text = (text or "").strip()
    if _BREAK.search(text):
        out: list[str] = []
        for i, side in enumerate(_BREAK.split(text)):
            if i:
                out.append(SEP)
            side = side.strip()
            if side:
                out += [side] if is_nl(side) and ("," not in side or side.rstrip().endswith((".", "!", "?"))) else split_tags(side)
        return out, False
    if re.search(r"\n\s*\n", text):
        return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()], True
    return split_tags(text), False


def read_caption(image: str) -> tuple[list[str], bool]:
    try:
        with open(sidecar(image), encoding="utf-8", errors="replace") as f:
            return split_caption(f.read())
    except OSError:
        return [], False


def read_tags(image: str) -> list[str]:
    return read_caption(image)[0]


def join_caption(tags: list[str], paragraphs: bool = False) -> str:
    if paragraphs:
        return "\n\n".join(t for t in tags if t.strip())
    if SEP not in tags:
        return ", ".join(tags)
    sides, cur = [], []
    for t in tags:
        if t == SEP:
            sides.append(cur)
            cur = []
        else:
            cur.append(t)
    sides.append(cur)
    return f" {SEP} ".join(", ".join(x) for x in sides if x)


def write_caption(image: str, tags: list[str], paragraphs: bool = False) -> None:
    """Writes the .txt sidecar; an empty tag list removes it (undo of a first caption leaves no empty file)."""
    path = sidecar(image)
    if not tags:
        if os.path.exists(path):
            os.remove(path)
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(join_caption(tags, paragraphs))
    os.replace(tmp, path)


def write_tags(image: str, tags: list[str]) -> None:
    write_caption(image, tags)


def load(folder: str, recursive: bool = True) -> dict[str, tuple[list[str], bool]]:
    return {p: read_caption(p) for p in list_images(folder, recursive)}


# ---- filtering ----
def _term_hit(term: str, low: list[str]) -> bool:
    if term.startswith("*") and term.endswith("*") and len(term) > 2:
        return any(term[1:-1] in t for t in low)
    if term.endswith("*"):
        return any(t.startswith(term[:-1]) for t in low)
    return term in low


def matches(tags: list[str], query: str) -> bool:
    """query: comma-separated terms. `-tag` excludes, `tag*` is a prefix, `*part*` a substring, `:untagged` = empty."""
    low = [t.lower() for t in tags]
    for raw in query.split(","):
        term = raw.strip().lower()
        if not term:
            continue
        neg = term.startswith("-")
        term = term[1:].strip() if neg else term
        hit = (not low) if term == ":untagged" else _term_hit(term, low)
        if hit == neg:
            return False
    return True


def counts(captions: dict[str, list[str]], files) -> Counter:
    c = Counter()
    for f in files:
        c.update(captions.get(f, ()))
    return c


# ---- edits; each returns the new tag list ----
def _has(tags, tag) -> bool:
    return tag.lower() in {t.lower() for t in tags}


def add(tags: list[str], new: list[str], at_start: bool = False) -> list[str]:
    extra = [t for t in new if not _has(tags, t)]
    return extra + tags if at_start else tags + extra


def remove(tags: list[str], drop: list[str]) -> list[str]:
    """Drop tags by name (case-insensitive); `tag*` and `*part*` wildcards work like the filter box."""
    return [t for t in tags if not any(_term_hit(d.strip().lower(), [t.lower()]) for d in drop if d.strip())]


def replace(tags: list[str], find: str, repl: str) -> list[str]:
    """Whole-tag replace (case-insensitive); an empty replacement removes the tag."""
    f = find.strip().lower()
    out = [repl.strip() if t.lower() == f else t for t in tags]
    return split_tags(", ".join(t for t in out if t))


def replace_text(tags: list[str], find: str, repl: str) -> list[str]:
    """Replace text *inside* tags (case-insensitive): "hair" -> "locks" turns "long hair" into "long locks"."""
    if not find:
        return list(tags)
    pat = re.compile(re.escape(find), re.I)
    return split_tags(", ".join(t for t in (pat.sub(lambda _m: repl, x).strip() for x in tags) if t))


def keep_first(tags: list[str], n: int) -> list[str]:
    return list(tags[:n]) if n > 0 else list(tags)


def merge(old: list[str], new: list[str], mode: str) -> list[str] | None:
    """mode: merge | prepend | replace | skip. None = leave the file alone."""
    if mode == "skip" and old:
        return None
    if mode == "replace" or not old:
        return list(new)
    return add(new, old) if mode == "prepend" else add(old, new)


def compose(nl: str, tags: list[str], nl_first: bool = True, brk: bool = True) -> list[str]:
    """Natural language + tags as one part list, with the break between them when `brk`."""
    nl = nl.strip()
    if not nl:
        return list(tags)
    mid = [SEP] if brk and tags else []
    return [nl, *mid, *tags] if nl_first else [*tags, *mid, nl]


def merge_nl(old: list[str], nl: str, mode: str, brk: bool = True) -> list[str] | None:
    """Add generated prose to a caption. mode: prepend | append | replace | skip. Existing prose is kept (joined)."""
    nl = (nl or "").strip()
    if not nl or (mode == "skip" and old):
        return None
    if mode == "replace":
        return [nl]
    first = old.index(SEP) if SEP in old else None
    parts = [p for p in old if p != SEP]
    prose = [p for p in parts if is_nl(p)]
    tags = [p for p in parts if not is_nl(p)]
    if first is not None:
        nl_first = bool(old) and is_nl(old[0])
    else:
        nl_first = mode == "prepend"
    if prose:
        nl = f"{nl} {' '.join(prose)}" if mode == "prepend" else f"{' '.join(prose)} {nl}"
    else:
        nl_first = mode == "prepend"
    return compose(nl, tags, nl_first, brk)


if __name__ == "__main__":
    assert split_caption("A man sits on a bench. ||| 1boy, bench") == (["A man sits on a bench.", SEP, "1boy", "bench"], False)
    assert join_caption(["1boy", "bench", SEP, "A man sits on a bench."]) == "1boy, bench ||| A man sits on a bench."
    assert merge_nl(["1boy", "cage"], "A man sits in a cage here.", "prepend") == ["A man sits in a cage here.", SEP, "1boy", "cage"]
    assert merge_nl(["1boy"], "A man sits in a cage here.", "append", False) == ["1boy", "A man sits in a cage here."]
    assert merge_nl(["A long old sentence goes here.", SEP, "1boy"], "New words appear right here.", "append")[0].endswith("New words appear right here.")
    t = ["1girl", "Solo", "long hair"]
    assert matches(t, "solo, -boy") and not matches(t, "-solo") and matches(t, "long*") and matches(t, "*hai*")
    assert matches([], ":untagged") and not matches(t, ":untagged") and matches(t, "-:untagged")
    assert add(t, ["solo", "smile"]) == ["1girl", "Solo", "long hair", "smile"]
    assert add(t, ["smile"], at_start=True)[0] == "smile"
    assert remove(t, ["SOLO"]) == ["1girl", "long hair"]
    assert replace(t, "long hair", "short hair") == ["1girl", "Solo", "short hair"]
    assert replace(t, "solo", "") == ["1girl", "long hair"]
    assert remove(t, ["long*"]) == ["1girl", "Solo"] and remove(t, ["*hai*", "1girl"]) == ["Solo"]
    assert replace_text(t, "hair", "locks") == ["1girl", "Solo", "long locks"] and replace_text(t, "solo", "") == ["1girl", "long hair"]
    assert keep_first(t, 2) == ["1girl", "Solo"]
    assert merge(t, ["a"], "skip") is None and merge([], ["a"], "skip") == ["a"]
    assert merge(["x"], ["a", "x"], "prepend") == ["a", "x"] and merge(["x"], ["a"], "merge") == ["x", "a"]
    tags, para = split_caption("A cat sits on a windowsill, sunlight behind it.\n\nThe room is quiet, warm and dim.")
    assert para and tags == ["A cat sits on a windowsill, sunlight behind it.", "The room is quiet, warm and dim."]
    assert join_caption(tags, para) == "A cat sits on a windowsill, sunlight behind it.\n\nThe room is quiet, warm and dim."
    assert split_caption("1girl, solo") == (["1girl", "solo"], False)
    assert split_caption("1girl\nsolo") == (["1girl", "solo"], False)
    assert split_caption("") == ([], False)
    print("tagedit ok")
