"""Donate — the one tucked-away way to chip in (V7).

Its own tab, last in the tab row, since V19 — the same words
the Switches-tab row (V7) used to show, now on the tab
itself. The small panel function below still exists, for
anything that wants to open it. GUI-ONLY since V8
(2026-11-08): the donate link is for the GUI version — the
CLI has no `donate` command any more, and this module is no
longer used by the CLI at all.
There is no Donate button on the Chat tab, no pop-up, no
nagging — the tab is there for anyone who wants to chip in
towards future apps, and nothing ever asks twice.

This module imports no tkinter at module level: the panel
function imports it lazily. The handle below is a Cash App
username, not a personal name — it is the one identifier the
Donate tab exists to show, and it appears nowhere else in
the tree. The contact link below is Bunny's own Facebook
profile, for issues with Wren — it appears only on the
Donate tab.
"""

# Cash App handle donations go to.
HANDLE = "$Zoeflapjacks"

ROW_LABEL = "💜 Donate — support future apps"

ROW_EXPLANATION = ("Wren is free while it is being tested. If "
                   "future apps are worth chipping in for, the "
                   "Donate panel says where — nothing here pops "
                   "up or asks again.")

HEADING = "Please donate to help improve Wren and keep the project going."

DETAIL = "donate to $Zoeflapjacks on Cash App"

COPY_BUTTON_TEXT = "Tap to copy $Zoeflapjacks"

COPIED_TEXT = "Copied: $Zoeflapjacks — paste it into Cash App."

# Where to reach the developer about problems with Wren.
CONTACT_URL = ("https://www.facebook.com/profile.php?"
               "id=61595590571273&mibextid=ZbWKwL")

CONTACT_LINE = ("For issues, contact the developer on Facebook at "
                + CONTACT_URL)

# Wren on GitHub (V40.9): the project's home — same kind of
# clickable link as the Facebook contact link above.
GITHUB_URL = "https://github.com/bunnyxoii/wren"

GITHUB_LINE = "Wren on GitHub: " + GITHUB_URL


def donate_lines():
    """The Donate words as plain lines — the panel and the CLI
    print exactly these, so the two can never disagree."""
    return [HEADING, DETAIL, HANDLE]


def donate_text():
    """The Donate words as one plain block (the CLI output)."""
    return "\n".join(donate_lines())


def copy_handle(clipboard):
    """Copy the handle to the clipboard.

    ``clipboard`` is any object with clipboard_clear() /
    clipboard_append() — a Tk root or a Toplevel qualifies, and
    so does a small fake in tests. Returns (ok, message): the
    message is the plain confirmation on success, and a plain
    reason on failure. Nothing raises."""
    try:
        clipboard.clipboard_clear()
        clipboard.clipboard_append(HANDLE)
    except Exception as e:
        return False, ("I could not copy that (%s) — the handle "
                       "is %s, to copy by hand."
                       % (e.__class__.__name__, HANDLE))
    return True, COPIED_TEXT


def open_donate_panel(parent):
    """Open the small Donate panel as a window on top of the
    main window. Returns the panel (a Toplevel) so tests can
    find its button and confirmation label. The panel never
    opens itself — only the Switches-tab row calls this."""
    import tkinter as tk
    from tkinter import ttk

    panel = tk.Toplevel(parent)
    panel.title("Donate")
    panel.geometry("420x220")
    panel.resizable(False, False)
    try:
        panel.transient(parent)
    except Exception:
        pass
    ttk.Label(panel, text=HEADING, wraplength=380,
              justify="left").pack(anchor="w", padx=12, pady=(12, 4))
    ttk.Label(panel, text=DETAIL, wraplength=380,
              justify="left").pack(anchor="w", padx=12, pady=2)
    ttk.Label(panel, text=HANDLE, wraplength=380,
              justify="left").pack(anchor="w", padx=12, pady=2)
    confirm_var = tk.StringVar(value="")
    # GitHub link (V40.9): same kind of clickable link as the
    # tab's — tap it and it opens in the browser; a failed
    # open says so plainly and names the address to copy.
    github_row = ttk.Frame(panel)
    github_row.pack(anchor="w", padx=12, pady=2)
    ttk.Label(github_row, text="Wren on GitHub: ").pack(side="left")

    def _open_github():
        try:
            import webbrowser
            webbrowser.open(GITHUB_URL)
        except Exception:
            confirm_var.set(
                "I could not open that link — the address is "
                "%s, to copy by hand." % GITHUB_URL)

    github_link = ttk.Label(github_row, text=GITHUB_URL,
                            foreground="blue", cursor="hand2")
    try:
        github_link.configure(font=("", 9, "underline"))
    except Exception:
        pass
    github_link.bind("<Button-1>", lambda _e: _open_github())
    github_link.pack(side="left")
    panel.donate_github_link = github_link
    confirm_label = ttk.Label(panel, textvariable=confirm_var,
                              wraplength=380, justify="left")
    confirm_label.pack(anchor="w", padx=12, pady=2)
    panel.donate_confirm_label = confirm_label

    def _on_copy():
        ok, message = copy_handle(panel)
        confirm_var.set(message)
        panel.donate_copy_ok = ok

    copy_button = ttk.Button(panel, text=COPY_BUTTON_TEXT,
                             command=_on_copy)
    copy_button.pack(anchor="w", padx=12, pady=8)
    panel.donate_copy_button = copy_button
    panel.donate_copy_ok = None
    return panel
