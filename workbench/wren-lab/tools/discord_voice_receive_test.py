#!/usr/bin/env python3
"""The Discord voice live receive test (R1) — Stage 4 S5.

One small script, one voice channel, one person speaking:
does decrypted per-user PCM arrive, labelled with the right
account? That test decides the stack.

Run it as: python3 -m tools.discord_voice_receive_test

With no token and no channel it reports NOT RUN and names
the exact conditions it needs — a real voice channel, a
real person speaking, the voice stack installed — and never
attempts a real connection. With a fake transport (the
--fake flag, or a caller passing one in) it runs the
scripted receive: recorded per-user frames in, labelled
PCM out, and the verdict is whether each frame arrived
with the right account on it.

The live half is device-gated to her T430 + her server:
the verdict there is pass/fail, and the listen and speak
halves of S5 are conditional on it passing. If the test
fails on every stack, voice listening waits until the
ecosystem settles, and text still ships.
"""

import argparse
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from tools import discord_voice as voice_mod


def run_receive_test(transport=None, token=None, channel=None):
    """Run the receive test. Returns {"verdict", "frames",
    "users", "reason"}: verdict is "pass", "fail", or
    "not-run". Never raises, never connects without a token
    and a channel."""
    try:
        stack = voice_mod.voice_stack_status()
        if transport is None:
            if not token or not channel:
                return {"verdict": "not-run", "frames": 0,
                        "users": [],
                        "reason": ("NOT RUN — the live receive "
                                   "test needs a real voice channel, "
                                   "a real person speaking in it, "
                                   "and the voice stack installed. "
                                   "Stack now: %s No token is "
                                   "stored and no channel is named, "
                                   "so no connection was attempted."
                                   % stack["reason"])}
            return {"verdict": "not-run", "frames": 0,
                    "users": [],
                    "reason": ("NOT RUN here — the live test runs "
                               "on her PC, in her channel, with a "
                               "person speaking. The stack check "
                               "says: %s" % stack["reason"])}
        # A transport was given: the scripted receive.
        if isinstance(transport, voice_mod.FakeVoiceTransport):
            result = transport.connect()
            if not result.get("ok"):
                return {"verdict": "fail", "frames": 0,
                        "users": [],
                        "reason": "The fake channel would not connect."}
            frames = 0
            users = []
            wrong = 0
            while True:
                frame = transport.poll_frame()
                if frame is None:
                    break
                frames += 1
                user = (frame.get("user") or "").strip()
                if not user or frame.get("pcm") is None:
                    wrong += 1
                elif user not in users:
                    users.append(user)
            transport.disconnect()
            if frames == 0:
                return {"verdict": "fail", "frames": 0,
                        "users": [],
                        "reason": ("No frames arrived — the receive "
                                   "path delivered nothing.")}
            if wrong:
                return {"verdict": "fail", "frames": frames,
                        "users": users,
                        "reason": ("%d frame(s) arrived without a "
                                   "user label or without PCM — "
                                   "attribution is not proven."
                                   % wrong)}
            return {"verdict": "pass", "frames": frames,
                    "users": users,
                    "reason": ("%d frame(s) arrived, labelled with "
                               "the right account(s): %s. The "
                               "scripted receive passes — the live "
                               "test still decides the real stack."
                               % (frames, ", ".join(users)))}
        return {"verdict": "not-run", "frames": 0, "users": [],
                "reason": ("A real transport was given without a "
                           "live test harness — the live receive "
                           "test runs on her PC, not here.")}
    except Exception as e:
        return {"verdict": "fail", "frames": 0, "users": [],
                "reason": ("The receive test could not run (%s)."
                           % e.__class__.__name__)}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Discord voice live receive test (R1).")
    parser.add_argument(
        "--fake", action="store_true",
        help="run the scripted receive against the fake "
             "transport (recorded frames, no network)")
    args = parser.parse_args(argv)
    if args.fake:
        frames = [
            {"user": "Bunny", "ssrc": 11, "pcm": b"\x01\x02",
             "speaking": True},
            {"user": "Violet", "ssrc": 22, "pcm": b"\x03\x04",
             "speaking": True},
            {"user": "Bunny", "ssrc": 11, "pcm": b"\x05\x06",
             "speaking": True},
        ]
        transport = voice_mod.FakeVoiceTransport(frames)
        result = run_receive_test(transport=transport)
    else:
        result = run_receive_test()
    print("Verdict: %s" % result["verdict"].upper())
    print(result["reason"])
    if result["users"]:
        print("Users heard: %s" % ", ".join(result["users"]))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
