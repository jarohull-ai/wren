"""Stage 2 S0 — TalkBack-label foundations: the GUI audit as tests.

Builds the real GUI headless (xvfb) and walks the widget tree:
  - every Button / Checkbutton / Radiobutton has non-empty text
  - every Entry / Combobox / Listbox / Treeview, and every
    Text that takes input, has a label: a sibling Label, a
    Label naming its row (a sibling of its parent frame), or a
    titled Labelframe it sits inside. A DISABLED Text is output,
    not an input — it takes no typing, its content announces
    itself, and it is exempt: the chat log carries no label row
    because one would cost the 16 px the chat-height floor
    needs (test_chat_layout, 480 px floor).
  - on each Notebook tab, when selected, every ENABLED interactive
    control is reachable by Tab (the focusNext chain) — hidden
    tabs are measured when they are selected, not from another tab
  - the Models tab scrolls (its content is taller than the window)
Skips plainly with no display — run under xvfb-run to prove live.
"""

import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from gui.app import WrenGui  # noqa: E402

BUTTON_TYPES = (ttk.Button, ttk.Checkbutton, ttk.Radiobutton)
INPUT_TYPES = (tk.Entry, tk.Text, tk.Listbox,
               ttk.Entry, ttk.Combobox, ttk.Treeview)
CONTROL_TYPES = (tk.Button, tk.Entry, tk.Text, tk.Listbox,
                 tk.Checkbutton, tk.Radiobutton, tk.Spinbox, tk.Scale,
                 ttk.Button, ttk.Entry, ttk.Combobox, ttk.Checkbutton,
                 ttk.Radiobutton, ttk.Treeview, ttk.Spinbox, ttk.Scale)


def _build_gui():
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip("no display for the GUI audit (%s)" % e)
    root.withdraw()
    app = WrenGui(root)
    root.update_idletasks()
    # The window must be MAPPED for Tk to compute the focus order
    # — a withdrawn root makes tk_focusNext return nothing.
    root.deiconify()
    root.update()
    return root, app


def _walk(widget, out):
    out.append(widget)
    for child in widget.winfo_children():
        _walk(child, out)


def _has_label(w):
    parent = w.nametowidget(w.winfo_parent())
    if any(isinstance(s, (tk.Label, ttk.Label))
           and (s.cget("text") or "").strip()
           for s in parent.winfo_children()):
        return True
    grandparent = parent.nametowidget(parent.winfo_parent())
    if any(isinstance(s, (tk.Label, ttk.Label))
           and (s.cget("text") or "").strip()
           for s in grandparent.winfo_children()):
        return True
    node = parent
    while node is not None:
        if isinstance(node, ttk.Labelframe) and \
                (node.cget("text") or "").strip():
            return True
        if str(node) == ".":
            break
        node = node.nametowidget(node.winfo_parent())
    return False


def _is_disabled(w):
    # ttk state is a tuple of flags (w.state()); tk state is
    # cget("state"). cget on a ttk widget returns a Tcl_Obj, not
    # the tuple, so it must not be used to test disabled-ness.
    try:
        return "disabled" in w.state()
    except Exception:
        pass
    try:
        return w.cget("state") == "disabled"
    except tk.TclError:
        return False


def test_every_button_has_text():
    root, app = _build_gui()
    try:
        widgets = []
        _walk(root, widgets)
        empty = [w for w in widgets if isinstance(w, BUTTON_TYPES)
                 and not (w.cget("text") or "").strip()]
        assert not empty, [str(w) for w in empty]
    finally:
        root.destroy()


def test_every_input_has_a_label():
    root, app = _build_gui()
    try:
        widgets = []
        _walk(root, widgets)
        # Disabled Texts are read-only output, not inputs —
        # exempt (see module docstring).
        unlabeled = [w for w in widgets if isinstance(w, INPUT_TYPES)
                     and not (isinstance(w, tk.Text)
                              and _is_disabled(w))
                     and not _has_label(w)]
        assert not unlabeled, [str(w) for w in unlabeled]
    finally:
        root.destroy()


def test_chat_log_is_label_free_output_by_design():
    # The chat log is disabled output, so the label rule exempts
    # it — and a label row here would cost the 16 px the
    # chat-height floor needs (test_chat_layout: 480 px floor).
    # Locks in the arrangement: log at row 0, no Label child in
    # its frame, and the exemption grounded in a real property.
    root, app = _build_gui()
    try:
        assert app.chat_log.cget("state") == "disabled"
        assert int(app.chat_log.grid_info()["row"]) == 0
        labels = [w for w in app._chat_frame.winfo_children()
                  if isinstance(w, (tk.Label, ttk.Label))]
        assert not labels, [w.cget("text") for w in labels]
    finally:
        root.destroy()


def test_chat_entry_has_a_visible_message_label():
    # The fix S0 was asked for first: the chat entry had no label.
    root, app = _build_gui()
    try:
        parent = app.chat_entry.nametowidget(
            app.chat_entry.winfo_parent())
        labels = [s.cget("text") for s in parent.winfo_children()
                  if isinstance(s, (tk.Label, ttk.Label))]
        assert any("Message:" in (t or "") for t in labels), labels
    finally:
        root.destroy()


def _walk_chain(start):
    chain, seen, cur = [], set(), start
    while cur is not None and str(cur) not in seen:
        seen.add(str(cur))
        chain.append(cur)
        try:
            cur = cur.tk_focusNext()
        except tk.TclError:
            break
    return chain


def test_every_enabled_control_reachable_by_tab_on_its_tab():
    root, app = _build_gui()
    try:
        widgets = []
        _walk(root, widgets)
        notebooks = [w for w in widgets if isinstance(w, ttk.Notebook)]
        assert notebooks, "no Notebook found"
        problems = []
        for nb in notebooks:
            ancestors = []
            node = nb
            while str(node) != ".":
                parent = node.nametowidget(node.winfo_parent())
                if isinstance(parent, ttk.Notebook):
                    ancestors.append((parent, node))
                node = parent
            for parent_nb, tab_child in reversed(ancestors):
                try:
                    parent_nb.select(tab_child)
                except tk.TclError:
                    pass
            root.update()
            tab_ids = list(nb.tabs())
            for tab_id in tab_ids:
                tab = nb.nametowidget(tab_id)
                text = nb.tab(tab_id, "text")
                try:
                    nb.select(tab)
                except tk.TclError:
                    continue
                root.update()
                sub = []
                _walk(tab, sub)
                controls = [w for w in sub
                            if isinstance(w, CONTROL_TYPES)
                            and w.cget("takefocus") not in (0, "0")
                            and not _is_disabled(w)]
                # Skip controls hidden under a nested notebook's
                # unselected sub-tab — they are measured when
                # that sub-tab is walked.
                def _on_selected_tabs(w):
                    node = w
                    while str(node) != ".":
                        parent = node.nametowidget(node.winfo_parent())
                        if isinstance(parent, ttk.Notebook):
                            try:
                                if parent.select() != str(node):
                                    return False
                            except tk.TclError:
                                return False
                        node = parent
                    return True
                controls = [w for w in controls
                            if _on_selected_tabs(w)]
                if not controls:
                    continue
                chain = _walk_chain(controls[0])
                chain_strs = {str(c) for c in chain}
                for w in controls:
                    if str(w) not in chain_strs:
                        problems.append("%s: %s %s"
                                        % (text, type(w).__name__, w))
        assert not problems, problems
    finally:
        root.destroy()


def test_models_tab_scrolls():
    # S0 overflow fix: the Models tab is 1275 px tall in a
    # 980x720 window — without the canvas the slot buttons and
    # the thinker picker below the fold were never mapped.
    root, app = _build_gui()
    try:
        root.update_idletasks()
        canvas = app._models_canvas
        assert isinstance(canvas, tk.Canvas)
        region = canvas.cget("scrollregion")
        assert region, "models canvas has no scrollregion"
        _x0, _y0, _x1, y1 = (int(float(v)) for v in region.split())
        assert y1 > canvas.winfo_height(), (
            "models content (%d px) fits the canvas (%d px) — "
            "scrollbar would have nothing to scroll"
            % (y1, canvas.winfo_height()))
    finally:
        root.destroy()


# (V26: the Images tab is gone, so the image-list height test
# that lived here went with it — pictures live in chat now.)
