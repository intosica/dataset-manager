# Changelog

## 1.3.0 — 2026-12-15
- New: **text + tags with a break.** Florence and JoyCaption prose can be put first (Prepend) or last (Append) in the
  caption, split from the tags by a break — `A man in a cage. ||| 1boy, cage, …` (the `keep_tokens_separator` of
  sd-scripts and Anima-TrainFlow, which use `|||`). Switch and break text: Tag Editor → Auto-tag / JoyCaption, Preferences → General.
- Florence-2: new Short caption task; Detailed/More detailed/Short captions are written as sentences, Dense/OCR as tags.
  Prepend / Append / Replace / Skip work for all taggers.
- Florence models are now also found through ComfyUI's `extra_model_paths.yaml` (`LLM:` entries on other drives),
  next to models/LLM, so nothing is downloaded twice.
- MCP: `florence_models` tool, `auto_tag` takes `florence_task`, `joycaption` can add to an existing caption.

## 1.2.0 — 2026-12-15
- New: MCP server (`dataset-manager-mcp`, 29 tools) so AI agents can drive the app: library overview, tag/caption search
  and batch edit, AI tagging, JoyCaption, **aesthetic scoring and culling** (aesthetic-predictor-v2.5, cached), low-quality
  detection, duplicates, orphans, organize, upscale, collecting from engines/imageboards, settings and job control.
- Safety: agents only reach the library plus folders you list; Read-only switch; bulk changes need `confirm=true`; deletes go to the Trash.
- New: Preferences → MCP page (status, copy-paste client config, read-only, extra folders, tool list); About mentions it.
- Fix: Library landscape/portrait/square counts now come from real pixel size, not the folder an image sits in.

## 1.1.1 — 2026-12-13
- Fix: Library showed the whole data folder as one collection when it had stray images in its root; it now lists the subfolders.
- Maintenance: new "Purge orphaned files" step (off by default) moves images without a matching .txt, and .txt files without a matching image, to the Trash.

## 1.1.0 — 2026-12-13
- Collect: tag suggestions for the positive (Search terms) and Negative tags boxes on Danbooru, Gelbooru and Rule34.xxx.
  The next tag is completed from the selected board's own autocomplete, so searches use its exact spelling.
  ↑/↓ choose, Tab/Enter accept, Esc closes. Switching source switches the board suggestions come from.
- Danbooru is behind a Cloudflare challenge, so its suggestions fall back to the hidden browser when plain HTTP is refused.

## 1.0.0
- Initial release.
