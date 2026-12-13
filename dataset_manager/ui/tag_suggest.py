"""Imageboard tag suggestions under a caption box or an entry: type, pick with ↑/↓ + Tab/Enter (or click)."""
from __future__ import annotations

from gi.repository import Gdk, GLib, Gtk

from ..core import tagsuggest
from .widgets import run_background


class Suggester:
    """Attach to a Gtk.TextView or a Gtk.Editable (Adw.EntryRow). `board()` returns the selected board key or ""."""

    def __init__(self, widget, settings, board):
        self.w, self.settings, self.board = widget, settings, board
        self.is_text = isinstance(widget, Gtk.TextView)
        self._tok = self._timer = 0
        self._busy = False                      # set while we edit the text ourselves
        self.pop = Gtk.Popover(autohide=False, has_arrow=False, position=Gtk.PositionType.BOTTOM, can_focus=False)
        self.pop.set_parent(widget)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, can_focus=False)
        self.list.connect("row-activated", lambda _l, r: self._accept(r))
        self.pop.set_child(Gtk.ScrolledWindow(child=self.list, max_content_height=240, propagate_natural_height=True,
                                              min_content_width=260))
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        widget.add_controller(keys)
        (widget.get_buffer() if self.is_text else widget).connect("changed", lambda _b: self._changed())
        widget.connect("unrealize", lambda _w: self.pop.unparent())

    # ---- text access: the tag being typed is everything after the last comma/newline before the cursor
    def _text(self) -> tuple[str, int]:
        if self.is_text:
            b = self.w.get_buffer()
            return b.get_text(b.get_start_iter(), b.get_end_iter(), False), b.get_iter_at_mark(b.get_insert()).get_offset()
        return self.w.get_text(), self.w.get_position()

    def _current(self) -> tuple[int, int, str]:
        text, pos = self._text()
        start = max(text.rfind(",", 0, pos), text.rfind("\n", 0, pos)) + 1
        return start, pos, text[start:pos]

    def _changed(self) -> None:
        if self._busy:
            return
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if not self.board():
            return self.hide()
        self._timer = GLib.timeout_add(250, self._fetch)

    def _fetch(self) -> bool:
        self._timer = 0
        board = self.board()
        term = self._current()[2]
        if not board or len(term.strip().lstrip("-~")) < 2:
            self.hide()
            return False
        self._tok += 1
        tok = self._tok
        run_background(lambda: tagsuggest.suggest(board, term, self.settings),
                       lambda res: self._show(tok, res), lambda _e: self.hide())
        return False

    def _show(self, tok: int, res) -> None:
        if tok != self._tok:
            return
        if not res or not self._focused():
            return self.hide()
        while (r := self.list.get_row_at_index(0)):
            self.list.remove(r)
        for tag, count in res:
            row = Gtk.ListBoxRow()
            row.tag = tag
            box = Gtk.Box(spacing=12, margin_start=8, margin_end=8, margin_top=4, margin_bottom=4)
            box.append(Gtk.Label(label=tag, xalign=0, hexpand=True))
            box.append(Gtk.Label(label=f"{count:,}" if count else "", css_classes=["dim-label", "numeric"]))
            row.set_child(box)
            self.list.append(row)
        self.list.select_row(self.list.get_row_at_index(0))
        if self.is_text:
            b = self.w.get_buffer()
            r = self.w.get_iter_location(b.get_iter_at_mark(b.get_insert()))
            x, y = self.w.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, r.x, r.y + r.height)
            self.pop.set_pointing_to(Gdk.Rectangle(x=x, y=y, width=1, height=1))
        self.pop.popup()

    def _focused(self) -> bool:
        root = self.w.get_root()
        f = root.get_focus() if root else None
        return f is not None and (f is self.w or f.is_ancestor(self.w))

    def hide(self) -> None:
        self._tok += 1
        if self.pop.get_visible():
            self.pop.popdown()

    def _key(self, _c, keyval, _code, _mods) -> bool:
        if not self.pop.get_visible():
            return False
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            row = self.list.get_selected_row()
            i = (row.get_index() if row else -1) + (1 if keyval == Gdk.KEY_Down else -1)
            self.list.select_row(self.list.get_row_at_index(i % len(list(self._rows()))))
            return True
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter) and (row := self.list.get_selected_row()):
            self._accept(row)
            return True
        if keyval == Gdk.KEY_Escape:
            self.hide()
            return True
        return False

    def _rows(self):
        i = 0
        while (r := self.list.get_row_at_index(i)):
            yield r
            i += 1

    def _accept(self, row) -> None:
        start, pos, cur = self._current()
        neg = "-" if cur.strip().startswith("-") else ""
        lead = " " if start and cur[:1] == " " else ""
        new = f"{lead}{neg}{row.tag}, "
        self._busy = True
        try:
            if self.is_text:
                b = self.w.get_buffer()
                s, e = b.get_iter_at_offset(start), b.get_iter_at_offset(pos)
                b.delete(s, e)
                b.insert(b.get_iter_at_offset(start), new)
            else:
                self.w.delete_text(start, pos)
                p = start
                self.w.insert_text(new, -1, p)
                self.w.set_position(start + len(new))
        finally:
            self._busy = False
        self.hide()
