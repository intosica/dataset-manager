# Changelog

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
