"""Wren avatar demo — a RUNNING program, not stills.

Runs the pieced avatar from ``gui.avatar.wren_avatar`` (the SAME
module the GUI uses — no second renderer, no second FK, no second
pose table) through all nine expressions + the wave + the moving
lips, in sequence, each with a visible label naming what is
showing. If the demo and the app disagree, the demo is wrong.

Run from the build tree, no extra setup::

    python3 demo_avatar.py            # click around by hand
    python3 demo_avatar.py --run-all  # play the whole sequence at once

Controls: "Run all" plays the whole sequence; every expression,
the wave, and the lips test also have their own button; Motion
ON/OFF and Avatar ON/OFF toggles prove the still-frame and
blank-panel behaviour at the panel level.

Honest labels: the mouth moves with speech as simple open/close,
not true lip-sync. Shrug and open arms are partial poses (the
shoulder caps are part of the torso and cannot rise; a straight
T-spread is impossible), and the point goes across the body (a
straight outward point is impossible) — the status line says so
where it applies.

Stdlib + Pillow only. If Pillow is missing, the demo says so
plainly in a small window instead of crashing — the avatar is
unavailable, nothing else breaks.
"""

import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

BG = "#080709"          # Void Black — same as the app
PANEL_WIDTH = 300

SAMPLE_LINE = "This is a test of the moving lips."

# What each expression would be picked for (the trigger phrases
# from the picker's strong-match table). Shown in the status line.
TRIGGERS = {
    "shrug": "Trigger: \"I don't know\" / \"not sure\". Partial — "
             "arms lift; the shoulder caps are part of the torso "
             "and cannot rise.",
    "folded": "Trigger: \"Nope\" / \"I won't\" — a refusal.",
    "hips": "Trigger: \"All done\" / \"I did it\".",
    "thumbs": "Trigger: \"You're right\" / \"Got it\" — agreement.",
    "point": "Trigger: \"Look at...\" / \"Check out...\". Pointing "
             "across the body — a straight outward point is "
             "impossible with this rig.",
    "clap": "Trigger: \"Well done\" / \"You did it\" — celebration. "
            "Hands meet and part 3 times during the hold.",
    "think": "Trigger: \"Let me think...\" Hand beside the jaw, "
             "fingers down, head tilted.",
    "open": "Trigger: \"Welcome back\" / \"Good to see you\". "
            "Partial — bent-elbow welcome; a straight T-spread "
            "is impossible.",
    "heart": "Trigger: \"I promise...\" — hand flat over the chest.",
    "wave": "Trigger: a short greeting (under 100 chars).",
}

# Short names for the expression buttons. The big label above the
# avatar already carries the trigger phrase, so the buttons only
# need the name — the full "Name — trigger" text does not fit a
# 22-char button (the "Hand on heart" button clipped).
BUTTON_LABELS = {
    "shrug": "Shrug",
    "folded": "Folded arms",
    "hips": "Hands on hips",
    "thumbs": "Thumbs up",
    "point": "Pointing",
    "clap": "Clapping",
    "think": "Thinking",
    "open": "Open arms",
    "heart": "Hand on heart",
}
LABELS = {
    "rest": "Rest — idle sway",
    "shrug": "Shrug — \"I don't know\"",
    "folded": "Folded arms — refusal",
    "hips": "Hands on hips — \"All done\"",
    "thumbs": "Thumbs up — agreement",
    "point": "Pointing — \"Look at...\"",
    "clap": "Clapping — celebration",
    "think": "Thinking — \"Let me think...\"",
    "open": "Open arms — welcome",
    "heart": "Hand on heart — \"I promise...\"",
    "wave": "Wave — short greeting",
    "lips": "Lips — moving with speech",
    "motion_off": "Motion off — one still frame",
    "avatar_off": "Avatar off — blank panel",
    "done": "Done — all nine expressions + wave + lips shown",
}

REST_MS = 2000          # rest step at the start of Run all
STEP_GAP_MS = 200       # pause between steps so poses never overlap
LIPS_MS = 3000          # lips test length
MOTION_OFF_MS = 2500    # motion-off step length


def _pillow_missing_window():
    """Plain-language fallback when Pillow is not installed.

    The avatar needs Pillow, which is not part of the standard
    library; without it there is no avatar to show. Say so in a
    small window and exit cleanly — never a traceback.
    """
    import tkinter as tk

    root = tk.Tk()
    root.title("Avatar demo")
    root.configure(bg=BG)
    msg = ("The avatar needs Pillow, which is not installed here,\n"
           "so the avatar cannot be shown.\n\n"
           "Everything else is unaffected — install Pillow and\n"
           "run the demo again to see the avatar.")
    tk.Label(root, text=msg, bg=BG, fg="#e8e4f0",
             font=("TkDefaultFont", 12), justify="left",
             padx=24, pady=24).pack()
    tk.Button(root, text="Close", command=root.destroy).pack(pady=(0, 16))
    root.mainloop()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        from gui.avatar.wren_avatar import (
            POSE_MS,
            POSE_NAMES,
            WAVE_MS,
            AvatarPanel,
        )
    except ImportError:
        print("The avatar needs Pillow, which is not installed here, "
              "so the avatar cannot be shown.", file=sys.stderr)
        try:
            _pillow_missing_window()
        except Exception:
            pass
        return 0

    import tkinter as tk

    try:
        app = DemoAvatarApp(POSE_MS, WAVE_MS, POSE_NAMES, AvatarPanel)
    except FileNotFoundError as exc:
        # A piece PNG is missing from gui/avatar/pieces/.
        print("The avatar cannot be shown: %s" % exc, file=sys.stderr)
        try:
            _pieces_missing_window(str(exc))
        except Exception:
            pass
        return 0
    if "--run-all" in argv:
        app.root.after(600, app.run_all)
    app.root.mainloop()
    return 0


def _pieces_missing_window(detail):
    """Plain-language fallback when a piece file is missing."""
    import tkinter as tk

    root = tk.Tk()
    root.title("Avatar demo")
    root.configure(bg=BG)
    msg = ("The avatar cannot be shown — an art piece is missing:\n\n"
           + detail + "\n\nNothing else is affected.")
    tk.Label(root, text=msg, bg=BG, fg="#e8e4f0",
             font=("TkDefaultFont", 12), justify="left",
             padx=24, pady=24).pack()
    tk.Button(root, text="Close", command=root.destroy).pack(pady=(0, 16))
    root.mainloop()


class DemoAvatarApp:
    """The demo window: avatar on the left, controls on the right.

    ``on_step`` is a test hook (default None): when set, it is
    called with the step key ("rest", "shrug", ..., "wave",
    "lips", "motion_off", "done") each time a Run-all step
    starts, so a driver can take a screenshot at the hold
    point. It changes nothing on screen.
    """

    def __init__(self, pose_ms, wave_ms, pose_names, panel_cls):
        import tkinter as tk

        self._tk = tk
        self.pose_ms = pose_ms
        self.wave_ms = wave_ms
        self.pose_names = tuple(pose_names)
        self.on_step = None

        self.root = tk.Tk()
        self.root.title("Avatar demo")
        self.root.configure(bg=BG)
        self.root.geometry("780x820")
        self.root.minsize(700, 720)

        # -- big state label + status line (always name what is showing)
        # Fixed heights (1 line / 2 lines) so the layout never shifts
        # — or pushes the bottom status bar off the window — when a
        # trigger line wraps to two lines.
        self.state_label = tk.Label(
            self.root, text=LABELS["rest"], bg=BG, fg="#e8e4f0",
            font=("TkDefaultFont", 16, "bold"), wraplength=740,
            justify="left", anchor="w", height=1)
        self.state_label.pack(fill="x", padx=16, pady=(12, 2))
        self.status_label = tk.Label(
            self.root, text="Idle sway: breathing, head tilt, "
            "weight shift. Feet stay planted.", bg=BG, fg="#9d97ad",
            font=("TkDefaultFont", 11), wraplength=740,
            justify="left", anchor="nw", height=2)
        self.status_label.pack(fill="x", padx=16, pady=(0, 8))

        # -- body: avatar left, controls right
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=16)
        avatar_frame = tk.Frame(body, bg=BG)
        avatar_frame.pack(side="left", anchor="n")
        controls = tk.Frame(body, bg=BG)
        controls.pack(side="left", anchor="n", fill="y", padx=(16, 0))

        self.panel = panel_cls(avatar_frame, width=PANEL_WIDTH)
        self.panel.canvas.pack()
        self.panel.set_avatar_on(True)
        self.panel.set_motion(True)

        # -- controls
        tk.Button(controls, text="Run all", width=22,
                  command=self.run_all).pack(pady=3)
        tk.Button(controls, text="Stop", width=22,
                  command=self.stop_all).pack(pady=3)
        tk.Label(controls, text="Expressions", bg=BG, fg="#9d97ad",
                 font=("TkDefaultFont", 11, "bold")).pack(pady=(10, 2))
        for name in self.pose_names:
            tk.Button(controls, text=BUTTON_LABELS[name], width=22,
                      command=lambda n=name: self.play_expression(n)
                      ).pack(pady=2)
        tk.Button(controls, text="Wave", width=22,
                  command=self.play_wave).pack(pady=2)
        tk.Button(controls, text="Talk test (lips 3s)", width=22,
                  command=self.play_lips).pack(pady=2)
        tk.Label(controls, text="Toggles", bg=BG, fg="#9d97ad",
                 font=("TkDefaultFont", 11, "bold")).pack(pady=(10, 2))
        self.motion_btn = tk.Button(controls, text="Motion: ON",
                                    width=22, command=self.toggle_motion)
        self.motion_btn.pack(pady=2)
        self.avatar_btn = tk.Button(controls, text="Avatar: ON",
                                    width=22, command=self.toggle_avatar)
        self.avatar_btn.pack(pady=2)

        # -- bottom status bar (mirrors the state label)
        self.status_bar = tk.Label(
            self.root, text="Ready.", bg=BG, fg="#9d97ad",
            font=("TkDefaultFont", 11), anchor="w")
        self.status_bar.pack(fill="x", padx=16, pady=(8, 12))

        self._seq_after_id = None
        self._revert_after_id = None
        self._seq_running = False
        self._seq_motion_off = False
        self._lips_after_id = None

    # -- state display --------------------------------------------------
    def _set_state(self, key, status=None):
        self.state_label.config(text=LABELS[key])
        if status is None:
            status = TRIGGERS.get(key, "")
        self.status_label.config(text=status)
        self.status_bar.config(text=LABELS[key])

    def _set_status_only(self, status):
        self.status_label.config(text=status)
        self.status_bar.config(text=status)

    # -- single plays ----------------------------------------------------
    def _busy_reason(self):
        """Plain reason a single play cannot start right now, or None."""
        if self._seq_running:
            return "Run all is playing — press Stop first to play one thing."
        if self.panel._pose is not None:
            return "A pose is already playing — wait for it to finish."
        if not self.panel.avatar_on:
            return "Avatar is off — turn it on first."
        if not self.panel.motion_on:
            return "Motion is off — expressions need motion on."
        return None

    def _schedule_revert(self, ms):
        self._cancel_revert()
        self._revert_after_id = self.root.after(
            ms, self._revert_to_rest)

    def _cancel_revert(self):
        if self._revert_after_id is not None:
            try:
                self.root.after_cancel(self._revert_after_id)
            except Exception:
                pass
            self._revert_after_id = None

    def _revert_to_rest(self):
        self._revert_after_id = None
        if self._seq_running:
            return
        if self.panel.avatar_on and self.panel.motion_on:
            self._set_state(
                "rest", "Idle sway: breathing, head tilt, "
                "weight shift. Feet stay planted.")
        elif self.panel.avatar_on:
            self._set_state(
                "motion_off", "Motion off: one still frame — no tick, "
                "no poses, no lips.")

    def play_expression(self, name):
        reason = self._busy_reason()
        if reason is not None:
            self._set_status_only(reason)
            return False
        if not self.panel.set_expression(name):
            self._set_status_only(
                "That expression did not start — motion or the avatar "
                "is off.")
            return False
        self._set_state(name, TRIGGERS.get(name, ""))
        self._schedule_revert(self.pose_ms + STEP_GAP_MS)
        return True

    def play_wave(self):
        reason = self._busy_reason()
        if reason is not None:
            self._set_status_only(reason)
            return False
        if not self.panel.set_expression("wave"):
            self._set_status_only(
                "The wave did not start — motion or the avatar is off.")
            return False
        self._set_state("wave", TRIGGERS["wave"])
        self._schedule_revert(self.wave_ms + STEP_GAP_MS)
        return True

    def play_lips(self):
        if self._seq_running:
            self._set_status_only(
                "Run all is playing — press Stop first to play one thing.")
            return False
        if self._lips_after_id is not None:
            self._set_status_only("The lips test is already running.")
            return False
        if not self.panel.avatar_on:
            self._set_status_only("Avatar is off — turn it on first.")
            return False
        if not self.panel.motion_on:
            self._set_status_only(
                "Motion is off — the lips do not move with motion off.")
            return False
        self.panel.set_speaking(True)
        self._set_state(
            "lips", "Saying: \"%s\" Mouth moves with speech — "
            "simple open/close, not true lip-sync. "
            "The face stays still — lips only." % SAMPLE_LINE)
        self._lips_after_id = self.root.after(LIPS_MS, self._end_lips)
        return True

    def _end_lips(self):
        self._lips_after_id = None
        self.panel.set_speaking(False)
        self._revert_to_rest()

    # -- toggles ----------------------------------------------------------
    def toggle_motion(self):
        on = not self.panel.motion_on
        self.panel.set_motion(on)
        self.motion_btn.config(text="Motion: ON" if on else "Motion: OFF")
        if on:
            self._set_state(
                "rest", "Motion back on — idle sway resumes.")
        else:
            self._cancel_revert()
            self._set_state(
                "motion_off", "Motion off: one still frame — no tick, "
                "no poses, no lips. A pose request now is refused.")

    def toggle_avatar(self):
        on = not self.panel.avatar_on
        self.panel.set_avatar_on(on)
        self.avatar_btn.config(text="Avatar: ON" if on else "Avatar: OFF")
        if on:
            self._set_state(
                "rest", "Avatar back on — idle sway resumes.")
        else:
            self._cancel_revert()
            self._set_state(
                "avatar_off", "Avatar off: blank panel. Turn it back "
                "on to see the avatar again.")

    # -- Run all -----------------------------------------------------------
    def run_all(self):
        if self._seq_running:
            self._set_status_only("Run all is already playing.")
            return False
        if self.panel._pose is not None or self._lips_after_id is not None:
            self._set_status_only(
                "Something is already playing — press Stop first.")
            return False
        if not self.panel.avatar_on:
            self.panel.set_avatar_on(True)
            self.avatar_btn.config(text="Avatar: ON")
        if not self.panel.motion_on:
            self.panel.set_motion(True)
            self.motion_btn.config(text="Motion: ON")
        # (key, duration_ms) in play order.
        self._seq_steps = [("rest", REST_MS)]
        for name in self.pose_names:
            self._seq_steps.append((name, self.pose_ms + STEP_GAP_MS))
        self._seq_steps.append(("wave", self.wave_ms + STEP_GAP_MS))
        self._seq_steps.append(("lips", LIPS_MS))
        self._seq_steps.append(("motion_off", MOTION_OFF_MS))
        self._seq_steps.append(("done", 0))
        self._seq_idx = 0
        self._seq_running = True
        self._seq_motion_off = False
        self._run_step()
        return True

    def _run_step(self):
        if not self._seq_running:
            return
        if self._seq_idx >= len(self._seq_steps):
            self._seq_running = False
            return
        key, duration = self._seq_steps[self._seq_idx]
        self._seq_idx += 1
        self._start_step(key)
        if duration > 0:
            self._seq_after_id = self.root.after(duration, self._run_step)
        else:
            self._seq_after_id = None
            self._seq_running = False

    def _start_step(self, key):
        if key == "rest":
            self._set_state(
                "rest", "Idle sway: breathing, head tilt, "
                "weight shift. Feet stay planted.")
        elif key == "lips":
            self.panel.set_speaking(True)
            self._set_state(
                "lips", "Saying: \"%s\" Mouth moves with speech — "
                "simple open/close, not true lip-sync. "
                "The face stays still — lips only." % SAMPLE_LINE)
            self.root.after(LIPS_MS,
                            lambda: self.panel.set_speaking(False))
        elif key == "motion_off":
            self.panel.set_motion(False)
            self.motion_btn.config(text="Motion: OFF")
            self._seq_motion_off = True
            refused = not self.panel.set_expression("thumbs")
            self._set_state(
                "motion_off", "Motion off: one still frame — no tick, "
                "no poses, no lips. A pose request was refused "
                "(%s). Motion back on to resume."
                % ("refused, as it should be" if refused
                   else "NOT refused — that is a bug"))
        elif key == "done":
            if self._seq_motion_off:
                self.panel.set_motion(True)
                self.motion_btn.config(text="Motion: ON")
                self._seq_motion_off = False
            self._set_state(
                "done", "All nine expressions + wave + lips shown. "
                "Motion is back on; idle sway resumes.")
        else:  # one of the nine expressions, or the wave
            started = self.panel.set_expression(key)
            self._set_state(key, TRIGGERS.get(key, ""))
            if not started:
                self._set_status_only(
                    "The %s did not start — it was refused. "
                    "That is a failure of the demo, not a feature."
                    % LABELS[key])
        if self.on_step is not None:
            try:
                self.on_step(key)
            except Exception:
                pass

    def stop_all(self):
        if self._seq_after_id is not None:
            try:
                self.root.after_cancel(self._seq_after_id)
            except Exception:
                pass
            self._seq_after_id = None
        self._cancel_revert()
        if self._lips_after_id is not None:
            try:
                self.root.after_cancel(self._lips_after_id)
            except Exception:
                pass
            self._lips_after_id = None
        self._seq_running = False
        self.panel.set_speaking(False)
        self.panel.stop_expression()
        if self._seq_motion_off:
            self.panel.set_motion(True)
            self.motion_btn.config(text="Motion: ON")
            self._seq_motion_off = False
        if self.panel.avatar_on and self.panel.motion_on:
            self._set_state(
                "rest", "Stopped. Idle sway: breathing, head tilt, "
                "weight shift. Feet stay planted.")
        elif self.panel.avatar_on:
            self._set_state(
                "motion_off", "Stopped. Motion off: one still frame.")
        else:
            self._set_state(
                "avatar_off", "Stopped. Avatar off: blank panel.")

    def stop(self):
        """Stop the panel tick (call on shutdown)."""
        try:
            self.panel.stop()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
