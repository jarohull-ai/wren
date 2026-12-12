"""GUI support package for the Wren desktop app.

- svg_render: the small SVG subset renderer (Canvas drawing).
  Kept even though no tab draws on it any more: the drawing
  tools still write SVG files, and the renderer still parses
  them (covered by tests/test_gui.py).
- project_store: plain-file project notes and tasks.
- switches_info: every switch, its explanation, its real flip.
- chat: one chat turn through the same modules as the CLI.
- app: the tkinter application itself.

The GUI calls the same modules the CLI calls — it never
re-implements a feature. See wren_gui.py at the tree root for
the entry point.
"""
