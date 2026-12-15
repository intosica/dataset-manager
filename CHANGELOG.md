# Changelog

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
