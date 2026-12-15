"""Aesthetic score filter: keeps images the model rates at or above a threshold (aesthetic-predictor-v2-5, 1–10).

Separate from `aesthetics.py` (the old, coarse cafe_aesthetic low-quality check): this one is a straight score that
the user sets per session. The model is ~1.6 GB of torch weights, loaded once per run.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import capabilities

MODEL = "aesthetic-predictor-v2-5"
NOTE = "scores 1–10; 5.5+ is a good photo, 6.5+ is striking"


@dataclass
class AestheticSpec:
    enabled: bool = False
    threshold: float = 5.5


class AestheticFilter:
    def __init__(self, spec: AestheticSpec, ctx=None):
        self.spec = spec
        self.ctx = ctx
        self.model = self.processor = None
        self.broken = False
        self._scored = 0

    @staticmethod
    def available() -> bool:
        return capabilities.has("aesthetic_predictor_v2_5")

    def _log(self, msg: str) -> None:
        if self.ctx is not None:
            self.ctx.log(msg)

    def _load(self) -> bool:
        if self.model is not None:
            return True
        if self.broken:
            return False
        try:
            self._log("Loading the aesthetic model (first run downloads ~1.6 GB)…")
            from aesthetic_predictor_v2_5 import convert_v2_5_from_siglip
            import torch
            self.model, self.processor = convert_v2_5_from_siglip(low_cpu_mem_usage=True, trust_remote_code=True)
            if torch.cuda.is_available():
                self.model = self.model.to("cuda", torch.bfloat16)
            self.model.eval()
            self._log("Aesthetic model ready.")
            return True
        except Exception as exc:
            self.broken = True
            self._log(f"Aesthetic filter off: {str(exc).splitlines()[0]}")
            return False

    def score(self, img) -> float:
        import torch
        p = next(self.model.parameters())
        px = self.processor(images=img, return_tensors="pt").pixel_values.to(p.device, p.dtype)
        with torch.inference_mode():
            out = self.model(px)
        logits = out.logits if hasattr(out, "logits") else out
        return float(logits.squeeze().float().cpu().numpy())

    def keep(self, img) -> bool:
        """True = keep. Keeps everything (and says why once) if the model cannot be loaded."""
        if not self._load():
            self.broken = True
            return True
        try:
            value = self.score(img)
        except Exception as exc:
            self.broken = True
            self._log(f"Aesthetic filter off: {str(exc).splitlines()[0]}")
            return True
        self._scored += 1
        if self.ctx is not None and self._scored % 20 == 1:
            self._log(f"Aesthetic: {value:.2f} (keep ≥ {self.spec.threshold:g})")
        return value >= self.spec.threshold


def score_files(files: list[str], ctx=None, use_cache: bool = True) -> dict[str, float]:
    """{path: score} for every readable image. Scores are cached by (path, size, mtime) in the shared sqlite cache,
    so re-scoring an unchanged library is instant. Raises RuntimeError when the model cannot be loaded."""
    import os
    from PIL import Image, ImageOps
    from .duplicates import open_cache

    db, out, todo = open_cache(), {}, []
    with db.lock:
        db.conn.execute("CREATE TABLE IF NOT EXISTS ascore (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, score REAL)")
        for f in files:
            try:
                st = os.stat(f)
            except OSError:
                continue
            row = db.conn.execute("SELECT score FROM ascore WHERE path=? AND size=? AND mtime_ns=?",
                                  (f, st.st_size, st.st_mtime_ns)).fetchone() if use_cache else None
            if row:
                out[f] = row[0]
            else:
                todo.append((f, st.st_size, st.st_mtime_ns))
    if todo:
        flt = AestheticFilter(AestheticSpec(True), ctx)
        if not flt._load():
            raise RuntimeError("The aesthetic model could not be loaded (needs torch + aesthetic-predictor-v2-5; "
                               "Preferences → System → Install, or the first run downloads ~1.6 GB).")
        new = []
        for i, (f, size, mtime) in enumerate(todo):
            if ctx is not None:
                if ctx.cancelled:
                    break
                ctx.progress(i, len(todo), f"Scoring {i + 1} / {len(todo)}")
            try:
                with Image.open(f) as im:
                    img = ImageOps.exif_transpose(im).convert("RGB")
                img.thumbnail((1024, 1024))                 # the model resizes to 384 px anyway
                out[f] = flt.score(img)
                new.append((f, size, mtime, out[f]))
            except Exception as exc:
                if ctx is not None:
                    ctx.log(f"  {os.path.basename(f)}: {exc}")
        with db.lock:
            db.conn.executemany("INSERT OR REPLACE INTO ascore VALUES (?,?,?,?)", new)
            db.conn.commit()
        if ctx is not None:
            ctx.progress(len(todo), len(todo), "")
    return out
