"""Preferences: an Adw.PreferencesDialog whose changes apply immediately (no OK / Cancel)."""
from __future__ import annotations

from pathlib import Path

import json
import os
import sys

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..core import capabilities, models, paths, pkgs
from ..core.browser import find_browser
from .widgets import CaptionEditor, ModelPicker, NoteRow, PathRow, TaskPanel, alert, hint, icon_button, run_background

DIRECTIONS = [("Enlarge and shrink", "both"), ("Enlarge only", "up"), ("Shrink only", "down")]


def _apply_row(row: Adw.EntryRow, fn) -> None:
    row.set_show_apply_button(True)
    row.connect("apply", lambda _r: fn())


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, state):
        super().__init__(title="Preferences", search_enabled=False)
        self.state = state
        s = state.settings

        # ---- General ----
        self.library = PathRow("Library folder")
        self.library.set_text(s.library_dir)
        self.browser = PathRow("Browser (Chrome or Chromium; empty = automatic)", mode="file")
        self.browser.set_text(s.browser_path)
        self.profile = PathRow("Browser profile (keeps logins and cookies)", mode="dir")
        self.profile.set_text(s.browser_profile_dir)
        self.headless = Adw.SwitchRow(title="Run the browser without a window",
                                      subtitle="Imageboards always run hidden, whatever this says.", active=s.headless)
        self.mature = Adw.SwitchRow(title="Mature content",
                                    subtitle="Shows Rule34.xxx in the Collect page's source list.", active=s.mature_content)
        g1 = Adw.PreferencesGroup(title="Library")
        g1.add(self.library)
        self.follow = Adw.SwitchRow(title="Tag Editor follows the Library page",
                                    subtitle="Open whichever collection is selected on the Library page.",
                                    active=s.tag_editor_follow_library)
        g1.add(self.follow)
        g1.add(self.mature)
        g2 = Adw.PreferencesGroup(title="Browser", description="Used for image searches.")
        for w in (self.browser, self.profile, self.headless):
            g2.add(w)
        g3b = Adw.PreferencesGroup(title="Captions with natural language",
                                   description="Florence and JoyCaption text goes first or last, split from the tags by "
                                               "this break. Anima-TrainFlow and sd-scripts use ‘|||’ "
                                               "(keep_tokens_separator).")
        self.break_text = Adw.EntryRow(title="Break text")
        self.break_text.set_text(s.caption_break_text)
        _apply_row(self.break_text, self._break_text_changed)
        g3b.add(self.break_text)
        general = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        general.add(g1)
        general.add(g3b)
        general.add(g2)
        for row in (self.library, self.browser, self.profile):
            _apply_row(row, self._general_changed)
        for w in (self.headless, self.follow, self.mature):
            w.connect("notify::active", lambda *_: self._general_changed())

        # ---- Upscaling ----
        self.target = Adw.SpinRow.new_with_range(64, 8192, 64)
        self.target.set_title("Default longer side (px)")
        self.target.set_value(s.target_dim)
        self.direction = Adw.ComboRow(title="Default direction", model=Gtk.StringList.new([d[0] for d in DIRECTIONS]))
        keys = [d[1] for d in DIRECTIONS]
        self.direction.set_selected(keys.index(s.scale_direction) if s.scale_direction in keys else 0)
        self.snap = Adw.SwitchRow(title="Round sizes to multiples of 64", active=s.snap_to_64)
        g3 = Adw.PreferencesGroup(title="Upscaling")
        for w in (ModelPicker(state), self.target, self.direction, self.snap):
            g3.add(w)
        for w, sig in ((self.target, "notify::value"), (self.direction, "notify::selected"), (self.snap, "notify::active")):
            w.connect(sig, lambda *_: self._upscale_changed())
        self.dirs_group = Adw.PreferencesGroup(title="Model folders",
                                               description="Extra folders searched for models (.pth, .pt, .safetensors).")
        add = icon_button("list-add-symbolic", "Add folder…", self._add_dir)
        self.dirs_group.set_header_suffix(add)
        self._dir_rows: list = []
        self._fill_dirs()
        up = Adw.PreferencesPage(title="Upscaling", icon_name="image-x-generic-symbolic")
        up.add(g3)
        up.add(self.dirs_group)

        # ---- Captions ----
        self.captions = CaptionEditor()
        self.captions.load(s.caption_spec())
        self.captions.changed.append(self._captions_changed)
        cap = Adw.PreferencesPage(title="Captions", icon_name="document-edit-symbolic")
        cap.add(self.captions)

        # ---- System ----
        sysp = Adw.PreferencesPage(title="System", icon_name="computer-symbolic", name="system")
        for g in self._system_groups():
            sysp.add(g)
        sysp.add(self._locations)

        for p in (general, up, cap, self._models_page(), self._mcp_page(), sysp):
            self.add(p)

    # ---- apply ----
    def _general_changed(self) -> None:
        s = self.state.settings
        lib_changed = s.library_dir != self.library.get_text()
        s.library_dir, s.browser_path = self.library.get_text(), self.browser.get_text()
        s.browser_profile_dir, s.headless = self.profile.get_text(), self.headless.get_active()
        s.tag_editor_follow_library = self.follow.get_active()
        s.mature_content = self.mature.get_active()
        self.state.save()
        self.state.settings_changed.emit()
        if lib_changed:
            self.state.library_changed.emit()

    def _break_text_changed(self) -> None:
        self.state.settings.caption_break_text = self.break_text.get_text().strip() or "|||"
        self.state.save()

    def _upscale_changed(self) -> None:
        s = self.state.settings
        s.target_dim, s.snap_to_64 = int(self.target.get_value()), self.snap.get_active()
        s.scale_direction = DIRECTIONS[self.direction.get_selected()][1]
        self.state.save()

    def _captions_changed(self) -> None:
        s = self.state.settings
        spec = self.captions.spec()
        if (spec.template, spec.good_tags, spec.low_tags, spec.extra_tags) == (
                s.caption_template, s.good_quality_tags, s.low_quality_tags, s.extra_tags):
            return
        s.caption_template, s.good_quality_tags = spec.template, spec.good_tags
        s.low_quality_tags, s.extra_tags = spec.low_tags, spec.extra_tags
        self.state.save()

    # ---- model folders ----
    def _fill_dirs(self) -> None:
        for r in self._dir_rows:
            self.dirs_group.remove(r)
        self._dir_rows = []
        for d in self.state.settings.model_dirs:
            row = Adw.ActionRow(title=GLib.markup_escape_text(str(d)))
            row.add_suffix(icon_button("user-trash-symbolic", "Remove", lambda d=d: self._remove_dir(d)))
            self.dirs_group.add(row)
            self._dir_rows.append(row)

    def _add_dir(self) -> None:
        dlg = Gtk.FileDialog(title="Add Model Folder")

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            if f and f.get_path():
                self.state.settings.model_dirs = [*self.state.settings.model_dirs, f.get_path()]
                self.state.save()
                self._fill_dirs()
        dlg.select_folder(self.get_root() if isinstance(self.get_root(), Gtk.Window) else None, None, done)

    def _remove_dir(self, d) -> None:
        self.state.settings.model_dirs = [x for x in self.state.settings.model_dirs if x != d]
        self.state.save()
        self._fill_dirs()

    # ---- system ----
    def _system_groups(self) -> list[Adw.PreferencesGroup]:
        s = self.state.settings

        # where packages go
        self.install_target = Adw.ComboRow(
            title="Install optional packages into",
            model=Gtk.StringList.new(["Virtual environment", "System site-packages"]))
        self.install_target.set_selected(1 if s.install_target == "system" else 0)
        self.venv_row = PathRow("Virtual environment folder")
        self.venv_row.set_text(s.venv_dir)
        self.venv_row.add_suffix(icon_button("edit-undo-symbolic", "Use the default folder", self._reset_venv))
        self.env_note = NoteRow()
        self.venv_row.connect("changed", lambda *_a: self._env_changed())
        self.install_target.connect("notify::selected", lambda *_a: self._env_changed())
        g_env = Adw.PreferencesGroup(
            title="Install location",
            description="Both targets work. A virtual environment is created next to the app's data and leaves the "
                        "flatpak runtime untouched; system installs go into your user's site-packages. Either way the "
                        "app finds the packages on start-up without a restart.")
        for w in (self.install_target, self.venv_row, self.env_note):
            g_env.add(w)
        self._env_changed()

        # one row per optional component
        self.feat_group = Adw.PreferencesGroup(
            title="Optional components",
            description="Install what you want from here; nothing is required to start the app.")
        self._feature_rows = []
        self._fill_features()

        loc = Adw.PreferencesGroup(title="Locations")
        for title, val in (("Application folder", paths.APP_DIR), ("Settings", s.file()),
                           ("Cache", paths.cache_dir()),
                           ("Browser", find_browser(s.browser_path) or "Playwright bundled Chromium"),
                           ("Portable mode", "yes" if paths.portable() else "no")):
            r = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(str(val)), subtitle_selectable=True)
            r.add_css_class("property")
            loc.add(r)
        self._locations = loc
        return [g_env, self.feat_group]

    def _env_changed(self) -> None:
        s = self.state.settings
        s.install_target = "system" if self.install_target.get_selected() else "venv"
        s.venv_dir = self.venv_row.get_text().strip()
        self.venv_row.set_sensitive(s.install_target == "venv")
        pkgs.activate(s)
        self.env_note.set_text("In use: " + pkgs.describe(s))
        self.state.save()

    def _reset_venv(self) -> None:
        self.venv_row.set_text("")

    def _fill_features(self) -> None:
        for r in self._feature_rows:
            self.feat_group.remove(r)
        self._feature_rows = []
        for f in capabilities.report():
            cmd = "pip install " + " ".join(f["pip"]) + (f" · then `{f['post']}`" if f.get("post") else "")
            row = Adw.ActionRow(title=GLib.markup_escape_text(f["what"]),
                                subtitle=GLib.markup_escape_text(cmd), subtitle_selectable=True)
            if f["ok"]:
                row.add_suffix(hint("installed"))
                icon = Gtk.Image(icon_name="object-select-symbolic")
                icon.add_css_class("success")
                row.add_suffix(icon)
            else:
                btn = Gtk.Button(label="Install")
                btn.add_css_class("pill")
                btn.set_valign(Gtk.Align.CENTER)
                btn.connect("clicked", lambda _b, mod=f["module"]: self._install(mod))
                row.add_suffix(btn)
            self.feat_group.add(row)
            self._feature_rows.append(row)

    def _install(self, module: str) -> None:
        f = capabilities.FEATURES[module]
        s = self.state.settings

        def job(ctx):
            ok = pkgs.install(s, f["pip"], ctx, extra_index=f.get("extra_index", ""))
            if ok and f.get("post"):
                ok = pkgs.run_extra(f["post"], ctx, settings=s)
            capabilities.refresh()
            return ok

        def done(_ok):
            self.state.settings_changed.emit()
            self._fill_features()
            self._fill_models()
        JobDialog(f"Install {f['pip'][0]}", pkgs.describe_target(s), job, done).present(self)

    # ---- MCP ----
    def _mcp_page(self) -> Adw.PreferencesPage:
        from .. import mcp_server
        s = self.state.settings
        page = Adw.PreferencesPage(title="MCP", icon_name="network-server-symbolic", name="mcp")
        flat = os.path.exists("/.flatpak-info")
        cmd = ["flatpak", "run", "--command=dataset-manager-mcp", "io.github.intosica.DatasetManager"] if flat \
            else [sys.executable, "-m", "dataset_manager.mcp_server"]
        cfg = json.dumps({"mcpServers": {"dataset-manager": {"command": cmd[0], "args": cmd[1:]}}}, indent=2)
        ok = mcp_server.mcp is not None
        g = Adw.PreferencesGroup(
            title="Let an AI agent use Dataset Manager",
            description="MCP (Model Context Protocol) lets agents such as Claude, Pi or Cursor browse the library, edit "
                        "tags and captions, score images for aesthetics, find duplicates and collect images. The agent "
                        "starts its own copy of the app's tool server — nothing listens on the network.")
        st = Adw.ActionRow(title="Status", subtitle="Ready — the “mcp” package is installed." if ok else
                           "The “mcp” package is missing. Install it with: pip install \"mcp&lt;2\"")
        g.add(st)
        page.add(g)

        cg = Adw.PreferencesGroup(title="Client configuration",
                                  description="Paste this into your agent's MCP settings (for example "
                                              "mcpServers in its JSON config).")
        row = Adw.ActionRow(title="Copy configuration", subtitle=" ".join(cmd))
        row.set_subtitle_selectable(True)
        btn = icon_button("edit-copy-symbolic", "Copy JSON")
        btn.connect("clicked", lambda _b: Gdk.Display.get_default().get_clipboard().set(cfg))
        row.add_suffix(btn)
        cg.add(row)
        view = Gtk.Label(label=cfg, selectable=True, xalign=0, wrap=True)
        view.add_css_class("monospace")
        view.set_margin_top(6)
        cg.add(view)
        page.add(cg)

        sg = Adw.PreferencesGroup(title="Safety")
        ro = Adw.SwitchRow(title="Read-only", subtitle="Agents can look and score, but not change, move or delete anything")
        ro.set_active(s.mcp_read_only)
        ro.connect("notify::active", lambda r, _p: self._mcp_changed(read_only=r.get_active()))
        sg.add(ro)
        self.mcp_roots = Adw.EntryRow(title="Extra folders agents may use (colon-separated; the library is always allowed)")
        self.mcp_roots.set_text(":".join(s.mcp_roots))
        _apply_row(self.mcp_roots, lambda: self._mcp_changed(roots=self.mcp_roots.get_text()))
        sg.add(self.mcp_roots)
        sg.add(hint("Deleting always goes to the Trash. Bulk changes need the agent to pass confirm=true."))
        page.add(sg)

        tg = Adw.PreferencesGroup(title=f"Tools ({len(mcp_server.TOOL_NAMES)})",
                                  description="Tell the agent to start with app_info and library_overview.")
        tg.add(Gtk.Label(label=", ".join(mcp_server.TOOL_NAMES), wrap=True, xalign=0, selectable=True))
        page.add(tg)
        return page

    def _mcp_changed(self, read_only=None, roots=None) -> None:
        s = self.state.settings
        if read_only is not None:
            s.mcp_read_only = read_only
        if roots is not None:
            s.mcp_roots = [r for r in (x.strip() for x in roots.split(":")) if r]
        self.state.save()

    # ---- models ----
    def _models_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Models", icon_name="system-search-symbolic", name="models")
        self._model_groups = []
        tag = Adw.PreferencesGroup(
            title="Tagging and captioning",
            description="Pick the folder (or file) each model lives in — an existing folder from another tool works. "
                        "Download saves into that folder, or into the app's own data folder when it is empty.")
        self._model_rows = {}
        for key in ("hydra", "wd", "joycaption"):
            m = models.MODELS[key]
            row = PathRow(m["name"] if key != "joycaption" else "JoyCaption",
                          mode="dir", placeholder=str(models.location(key, self.state.settings)))
            row.set_text(getattr(self.state.settings, m["setting"]))
            _apply_row(row, lambda k=key, r=row: self._model_path_changed(k, r))
            tag.add(row)
            note = NoteRow()
            tag.add(note)
            self._model_rows[key] = (row, note)
        self.florence_row = PathRow("Florence 2 models folder", mode="dir",
                                    placeholder="Auto-detect ComfyUI → models/LLM")
        self.florence_row.set_text(self.state.settings.florence_path)
        _apply_row(self.florence_row, self._florence_path_changed)
        tag.add(self.florence_row)
        self.florence_note = NoteRow()
        tag.add(self.florence_note)
        page.add(tag)

        # ---- text model: caption rewriting ----
        self.llm_group = Adw.PreferencesGroup(
            title="Text model (rewrite captions)",
            description="A text model that splits captions into paragraphs or trims repetition. It runs on this "
                        "computer and never changes a caption by itself — you still press Save Tags in the Tag Editor. "
                        "Uncensored, abliterated and heretic are de-refused builds; instruct is the maker's original. "
                        "Qwen2.5 1.5B is the fast default; 3B is more careful; the 27B needs a large GPU.")
        self.llm_row = PathRow("Model folder", placeholder=str(models.llm_root(self.state.settings)))
        self.llm_row.set_text(self.state.settings.llm_path)
        _apply_row(self.llm_row, self._llm_path_changed)
        self.llm_group.add(self.llm_row)
        self._llm_sync = True                 # guard while the combos are being filled
        self._llm_repos = list(models.LLM_REPOS)
        self.llm_model = Adw.ComboRow(title="Model")
        self.llm_model.set_model(Gtk.StringList.new([models.LLM_REPOS[r][0] for r in self._llm_repos]))
        self.llm_model.connect("notify::selected", lambda *_a: self._llm_changed())
        self.llm_group.add(self.llm_model)
        self.llm_quant = Adw.ComboRow(title="Size")
        self.llm_quant.set_subtitle("Q8_0 is the most faithful; Q4_K_M is the smallest")
        self.llm_quant.connect("notify::selected", lambda *_a: self._llm_changed())
        self.llm_group.add(self.llm_quant)
        self._llm_sync = False
        self.llm_note = NoteRow()
        self.llm_group.add(self.llm_note)
        self.llm_action = Adw.ActionRow(title="Download", subtitle="From Hugging Face")
        self.llm_btns = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.llm_action.add_suffix(self.llm_btns)
        self.llm_group.add(self.llm_action)
        page.add(self.llm_group)

        self.dl_group = Adw.PreferencesGroup(title="Downloads", description="From Hugging Face; interrupted downloads resume.")
        page.add(self.dl_group)
        self._dl_rows = []

        self.florence_group = Adw.PreferencesGroup(
            title="Florence 2 downloads",
            description="The same files ComfyUI-Florence2 uses. They are saved into the ComfyUI models/LLM folder "
                        f"({models.florence_download_root(self.state.settings)}).")
        page.add(self.florence_group)
        self._florence_rows = []

        self.cache_row = PathRow("Cache folder for CLIP, similarity and aesthetic models",
                                 placeholder="App cache (default)")
        self.cache_row.set_text(self.state.settings.hf_cache_dir)
        _apply_row(self.cache_row, self._cache_changed)
        self.cache_note = NoteRow()
        other = Adw.PreferencesGroup(title="Other models",
                                     description="Fetched by their libraries on first use. Download them now so the "
                                                 "first collection doesn't stall.")
        other.add(self.cache_row)
        other.add(self.cache_note)
        self.cache_clear = Adw.ActionRow(
            title="Cached model downloads",
            subtitle="Similarity, CLIP and aesthetic models in the cache folder. Removing them frees the space; they "
                     "download again when next needed.")
        clear_btn = Gtk.Button(label="Remove", valign=Gtk.Align.CENTER, css_classes=["pill"])
        clear_btn.connect("clicked", lambda _b: self._clear_cache())
        self.cache_clear.add_suffix(clear_btn)
        other.add(self.cache_clear)
        self.prefetch_group = other
        self._prefetch_rows = []
        page.add(other)
        self._fill_models()
        return page

    def _model_path_changed(self, key: str, row) -> None:
        setattr(self.state.settings, models.MODELS[key]["setting"], row.path())
        self.state.save()
        self._fill_models()

    # ---- text model ----
    def _llm_path_changed(self) -> None:
        self.state.settings.llm_path = self.llm_row.path()
        self.state.save()
        self._fill_models()

    def _llm_changed(self) -> None:
        if self._llm_sync:
            return
        s = self.state.settings
        repo = self._llm_repos[self.llm_model.get_selected()]
        quants = list(models.LLM_REPOS[repo][1])
        s.llm_repo = repo
        s.llm_file = models.LLM_REPOS[repo][1][quants[max(0, self.llm_quant.get_selected())]][0]
        self.state.save()
        self._fill_llm()
        self._fill_models()

    def _fill_llm(self, found: str | None = None) -> None:
        s = self.state.settings
        repo, fname = models.llm_choice(s)
        quants = list(models.LLM_REPOS[repo][1])
        self._llm_sync = True
        try:
            self.llm_model.set_selected(self._llm_repos.index(repo))
            self.llm_quant.set_model(Gtk.StringList.new(quants))
            files = [models.LLM_REPOS[repo][1][q][0] for q in quants]
            self.llm_quant.set_selected(files.index(fname) if fname in files else len(quants) - 1)
        finally:
            self._llm_sync = False
        while (child := self.llm_btns.get_first_child()) is not None:
            self.llm_btns.remove(child)
        ready = capabilities.has("llama_cpp")
        label, sizes = models.LLM_REPOS[repo]
        size = next((s for f, s in sizes.values() if f == fname), "")
        self.llm_action.set_subtitle(f"{fname} · {size}" if size else fname)
        if found:
            self.llm_action.set_title(label)
            b = Gtk.Button(label="Remove", valign=Gtk.Align.CENTER, css_classes=["pill"])
            b.connect("clicked", lambda _b: self._remove(model="llm", label=fname))
            self.llm_btns.append(b)
        else:
            self.llm_action.set_title("Download")
            b = Gtk.Button(label="Download", valign=Gtk.Align.CENTER, css_classes=["pill"])
            b.connect("clicked", lambda _b: self._download_llm())
            b.set_sensitive(ready)
            self.llm_btns.append(b)
        if not ready:
            self.llm_note.set_text("Needs llama-cpp-python: Preferences → System.")
        elif found:
            self.llm_note.set_text(f"Ready: {found}")
        else:
            self.llm_note.set_text(f"Not downloaded in {models.llm_root(s)}.")

    def _download_llm(self) -> None:
        s = self.state.settings
        JobDialog(f"Download {models.llm_choice(s)[1]}", str(models.llm_dir(s)),
                  lambda ctx: models.download_llm(s, ctx), lambda _ok: self._fill_models()).present(self)

    def _remove(self, model: str = "", repo: str = "", label: str = "") -> None:
        """Delete one downloaded model after a confirm; the model file may be large, so never silent."""
        def answered(rid):
            if rid != "remove":
                return
            if model:
                models.remove(model, self.state.settings)
            elif repo:
                models.remove("florence:" + repo.rsplit("/", 1)[-1], self.state.settings)
            from ..core import textllm
            textllm.unload()
            self._fill_models()
        alert(self.get_root(), f"Remove {label or 'this download'}?",
              "The files are deleted from this computer. You can download them again at any time.",
              [("cancel", "Cancel"), ("remove", "Remove")], destructive="remove", default="cancel",
              callback=answered)

    def _clear_cache(self) -> None:
        def answered(rid):
            if rid == "remove":
                models.clear_cache(self.state.settings)
                self._fill_models()
        alert(self.get_root(), "Remove the cached model downloads?",
              f"Deletes the Hugging Face and torch caches in {self.cache_row.path() or paths.cache_dir()}. They "
              "download again the next time a feature needs them.",
              [("cancel", "Cancel"), ("remove", "Remove")], destructive="remove", default="cancel",
              callback=answered)

    def _florence_path_changed(self) -> None:
        self.state.settings.florence_path = self.florence_row.path()
        self.state.save()
        self._fill_models()

    def _cache_changed(self) -> None:
        self.state.settings.hf_cache_dir = self.cache_row.path()
        self.state.save()
        self.cache_note.set_text("Takes effect the next time the app starts.")

    def _fill_models(self) -> None:
        s = self.state.settings

        def look():                        # folder walks: off the main thread
            j = models.find_joycaption(s)
            found = {k: models.status(k, s) for k in models.MODELS}
            found["joycaption_path"] = j and (j.get("model") or j.get("path"))
            found["florence"] = models.find_florence_models(s)
            found["llm"] = models.find_llm(s)
            return found
        self._models_tok = tok = getattr(self, "_models_tok", 0) + 1
        run_background(look, lambda f: self._fill_models_now(f) if tok == self._models_tok else None)

    def _fill_models_now(self, have_all: dict) -> None:
        s = self.state.settings
        for key, (_row, note) in self._model_rows.items():
            found = have_all.get("joycaption_path") if key == "joycaption" else have_all.get(key)
            note.set_text(f"Found: {found}" if found else f"Not found in {models.location(key, s)}")
        florence = have_all.get("florence", [])
        self._fill_llm(have_all.get("llm"))
        self.florence_group.set_description(
            "The same files ComfyUI-Florence2 uses. They are saved into the ComfyUI models/LLM folder "
            f"({models.florence_download_root(self.state.settings)}).")
        self.florence_note.set_text(
            "Found: " + ", ".join(m.name for m in florence) if florence else
            "No Florence 2 models found. ComfyUI's models/LLM folder is scanned automatically; download one below.")
        for r in self._dl_rows + self._prefetch_rows + self._florence_rows:
            (self.dl_group if r in self._dl_rows else
             self.prefetch_group if r in self._prefetch_rows else self.florence_group).remove(r)
        self._dl_rows, self._prefetch_rows, self._florence_rows = [], [], []
        needs = {"hydra": ["torch", "einops", "safetensors"], "wd": ["torch", "timm", "safetensors"],
                 "joycaption": ["llama_cpp"], "joycaption_hf": ["torch", "accelerate"]}
        for key, m in models.MODELS.items():
            have = have_all.get(key)
            row = Adw.ActionRow(title=GLib.markup_escape_text(m["name"]),
                                subtitle=GLib.markup_escape_text(f"{m['size']} · {m['repo']}"))
            missing = [n for n in needs[key] if not capabilities.has(n)]
            if missing:
                row.add_suffix(hint("needs " + ", ".join(missing)))
            row.add_suffix(self._state_suffix(have, lambda k=key: self._download(k),
                                              lambda k=key, n=m["name"]: self._remove(model=k, label=n)))
            self.dl_group.add(row)
            self._dl_rows.append(row)
        for key, (label, mods) in models.PREFETCH.items():
            row = Adw.ActionRow(title=GLib.markup_escape_text(label))
            missing = [n for n in mods if not capabilities.has(n)]
            if missing:
                row.set_subtitle("Install first: " + ", ".join(missing) + " (System page)")
            btn = self._state_suffix(False, lambda k=key: self._prefetch(k))
            btn.set_sensitive(not missing)
            row.add_suffix(btn)
            self.prefetch_group.add(row)
            self._prefetch_rows.append(row)
        needed = ["torch", "transformers", "timm", "einops"]
        missing = [n for n in needed if not capabilities.has(n)]
        for base, (repo, label, size) in models.FLORENCE_REPOS.items():
            have = any(m.repo == repo or Path(m.path).name == base for m in florence)
            row = Adw.ActionRow(title=GLib.markup_escape_text(label),
                                subtitle=GLib.markup_escape_text(f"{size} · {repo}"))
            if missing:
                row.add_suffix(hint("needs " + ", ".join(missing)))
            row.add_suffix(self._state_suffix(have, lambda r=repo: self._download_florence(r),
                                              lambda r=repo, n=label: self._remove(repo=r, label=n)))
            self.florence_group.add(row)
            self._florence_rows.append(row)

    @staticmethod
    def _state_suffix(done, on_click, on_remove=None) -> Gtk.Widget:
        if done:
            box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
            icon = Gtk.Image(icon_name="object-select-symbolic", tooltip_text="Downloaded")
            icon.add_css_class("success")
            box.append(icon)
            if on_remove is not None:
                btn = Gtk.Button(label="Remove", valign=Gtk.Align.CENTER, tooltip_text="Delete these files")
                btn.add_css_class("pill")
                btn.connect("clicked", lambda _b: on_remove())
                box.append(btn)
            return box
        btn = Gtk.Button(label="Download", valign=Gtk.Align.CENTER)
        btn.add_css_class("pill")
        btn.connect("clicked", lambda _b: on_click())
        return btn

    def _download(self, key: str) -> None:
        s = self.state.settings
        JobDialog(f"Download {models.MODELS[key]['name']}", str(models.download_dir(key, s)),
                  lambda ctx: models.download(key, s, ctx), lambda _ok: self._fill_models()).present(self)

    def _download_florence(self, repo: str) -> None:
        label = next((v[1] for v in models.FLORENCE_REPOS.values() if v[0] == repo), repo)
        JobDialog(f"Download {label}", str(models.florence_download_root(self.state.settings)),
                  lambda ctx: models.download_florence(repo, self.state.settings, ctx),
                  lambda _ok: self._fill_models()).present(self)

    def _prefetch(self, key: str) -> None:
        JobDialog("Download model", models.PREFETCH[key][0], lambda ctx: models.prefetch(key, ctx)).present(self)


class JobDialog(Adw.Dialog):
    """Runs one job (pip install, model download, …) with a live log. Closing it while busy asks first."""

    def __init__(self, title: str, subtitle: str, job, on_done=None):
        super().__init__(title=title, content_width=640, content_height=440)
        self.job, self.on_done = job, on_done
        toolbar = Adw.ToolbarView()
        bar = Adw.HeaderBar()
        bar.set_title_widget(Adw.WindowTitle(title=title, subtitle=subtitle))
        self.cancel_btn = Gtk.Button(label="Cancel")
        self.cancel_btn.connect("clicked", lambda _b: self.panel.cancel())
        bar.pack_start(self.cancel_btn)
        toolbar.add_top_bar(bar)
        self.panel = TaskPanel(min_height=280)
        self.panel.on_busy(lambda b: (self.cancel_btn.set_visible(b), self.set_can_close(not b)))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12,
                       margin_bottom=12)
        body.append(self.panel)
        toolbar.set_content(body)
        self.set_child(toolbar)
        self.connect("close-attempt", self._close_attempt)
        GLib.idle_add(self._start)

    def _start(self):
        title = self.get_title()

        def done(ok):
            self.panel.log("Done." if ok else "Did not finish — see the log above.")
            if self.on_done:
                self.on_done(ok)
        if not self.panel.run(self.job, done, name=title):
            self.set_can_close(True)
        return False

    def _close_attempt(self, _d) -> None:
        def answered(rid):
            if rid == "stop":
                self.panel.cancel()
        alert(self, "Stop this task?", f"“{self.get_title()}” is still running.",
              [("keep", "Keep Running"), ("stop", "Stop")], destructive="stop", default="keep", callback=answered)
