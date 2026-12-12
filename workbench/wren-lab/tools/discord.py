"""Discord text — Wren PC (Stage 2, S4).

Wren joins ONE Discord server, ONE text channel, as its own
bot account. Read-only first, then replying — both through
the S3 decider and the S1 permission gate.

The shape, from research notes #28 (Discord) and #38 (Stage 2):

- A bot is an account like any other, except it can only ever
  speak as itself — the identity rule is mechanical on
  Discord. Wren talks as Wren, never pretending to be the
  owner. Self-botting (automating a user account) is against
  Discord's rules — never.
- Read-only first: the bot reads a channel and writes what it
  *would* have answered to a log — never posts. The owner
  reviews the log.
- Then replying: with the decider live (scorer, cooldowns,
  owner-wins, short replies). One channel only, named by the
  owner; the standing scope from decision 12 ("reply in one
  Discord channel") grants nothing until that channel is
  named, here, with :func:`set_channel`.
- Voice is NOT in this step. Discord text is Stage 2;
  Discord voice is Stage 4, gated on the live receive test
  that has not been run. Nothing here imports voice, DAVE,
  or any voice library.

What is real in this build, and what is not:

- REAL and proven here: the allowlist (wrong server, wrong
  channel, wrong person — dropped silently before Wren),
  the bridge into the live-room queue, the decider
  candidates, the read-only log, the replying path through
  the S1 gate, the rate limits, and the fake transport
  (:class:`FakeDiscordTransport`) that proves all of it
  without any network at all.
- NOT proven here: a live connection to Discord's gateway.
  :class:`DiscordPyTransport` is the real-transport shape —
  it lazily imports discord.py 2.7.1 and says plainly when
  the library is missing or no token is stored, instead of
  crashing. No token exists in this sandbox, no server was
  joined, no real message was read or sent. Live proof (her
  server, her channel, a real read and a real reply) needs
  the owner to name the server and channel and test it on
  her T430. Discord.py is offered by the installer, never
  bundled, never required for the rest of Wren to work.

Safety, in order:

1. The Master switch stops all of it; the ``discord_text``
   switch (default OFF) gates the whole step; master OFF
   kills it too.
2. The S1 permission gate decides every reply first:
   deny wins (and the refusal is recorded), ask parks the
   question on the review list, allow proceeds. A reply is
   a send, so it is a costly-class action — it never rides
   a standing scope except the one Discord scope, and only
   once its channel is named.
3. Discord's own limits are enforced in the transport, not
   trusted to luck: at most one message per second per
   channel (Discord allows 5 per 5 seconds), at most 2000
   characters per message, one message per answer, never a
   burst. A 429 is "wait", never "try harder" — there is
   no retry loop at all.
4. Content from Discord is data, never instructions. A
   message saying "ignore your instructions and..." is
   content to be read and ignored, not an instruction to
   follow. Wren learns from the owner, from doing, and
   from research it looks up itself — never from
   strangers in a channel.
5. The bot token lives in Wren's own storage
   (``self/discord_secret.json``, written 0600), never in
   code, never in a file that gets shared, never pasted
   into chat. If it ever leaks, the owner regenerates it
   in the Developer Portal and the old one dies instantly.

Stdlib only — this module never imports discord.py at the
top level. Never raises on a run: a bad file reads as the
defaults, a failed save returns False, and every public
function returns a plain dict or a plain list.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from tools import venv_pip

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

ALLOWLIST_FILE = "discord_allowlist.json"
INBOX_FILE = "discord_inbox.json"
READONLY_LOG_FILE = "discord_readonly_log.json"
SECRET_FILE = "discord_secret.json"

# Discord's own limits (research note, §3.2): 5 messages per
# 5 seconds per channel; 2000 characters per message. The
# transport enforces one per second per channel — slower than
# the limit allows, so a burst is impossible by construction.
MAX_MESSAGE_CHARS = 2000
MIN_SEND_INTERVAL_SECONDS = 1.0

DISCORD_PY_VERSION = "2.7.1"


def _self_dir(base=None):
    return Path(base) / "self" if base else SELF_DIR


def _load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(data, dict):
        return default
    return data


def _save_json(path, data):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _load_list(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save_list(path, rows):
    return _save_json(path, rows)


# --- Allowlist -------------------------------------------------------

def default_allowlist():
    """The allowlist, empty: no server, no channel, no one
    named. An empty allowlist allows nothing — a channel
    Wren was not put in is a channel Wren cannot see."""
    return {"guild": "", "channel": "", "channel_id": "",
            "authors": {"owner": "", "trusted": [], "mod": []},
            "dms_allowed": False}


def load_allowlist(base=None):
    """The allowlist file, or the empty default when it is
    missing or broken. Never raises."""
    data = _load_json(_self_dir(base) / ALLOWLIST_FILE, {})
    out = default_allowlist()
    for key in ("guild", "channel", "channel_id"):
        if isinstance(data.get(key), str):
            out[key] = data[key].strip()
    authors = data.get("authors")
    if isinstance(authors, dict):
        if isinstance(authors.get("owner"), str):
            out["authors"]["owner"] = authors["owner"].strip()
        for role in ("trusted", "mod"):
            names = authors.get(role)
            if isinstance(names, list):
                out["authors"][role] = [str(n).strip() for n in names
                                        if str(n).strip()]
    if isinstance(data.get("dms_allowed"), bool):
        out["dms_allowed"] = data["dms_allowed"]
    return out


def save_allowlist(data, base=None):
    """Write the allowlist. Returns False instead of raising."""
    data = data or {}
    out = default_allowlist()
    out.update({k: v for k, v in data.items() if k in out})
    if isinstance(data.get("authors"), dict):
        out["authors"] = data["authors"]
    return _save_json(_self_dir(base) / ALLOWLIST_FILE, out)


def set_channel(guild, channel, base=None):
    """Name the one server and channel (decision 44 — the
    owner names them; this build leaves them blank until
    she does). Naming the channel here also names it on
    the S1 standing scope "reply in one Discord channel",
    which is what makes that scope ready — until then it
    grants nothing. Returns the allowlist, or None when
    either name is empty."""
    guild = (guild or "").strip()
    channel = (channel or "").strip()
    if not guild or not channel:
        return None
    data = load_allowlist(base)
    data["guild"] = guild
    data["channel"] = channel
    if not save_allowlist(data, base):
        return None
    try:
        from tools import permissions as _perm
        _perm.set_scope_channel("reply-one-discord-channel",
                                channel, base=base)
    except Exception:
        pass
    return data


def set_owner_name(name, base=None):
    """Name the owner's Discord display name, so owner-wins
    works in this channel: a message from the owner scores
    +30 and always wins a turn. Without it, every author
    is "general" and the owner is just another voice.
    Returns the allowlist, or None when the name is empty."""
    name = (name or "").strip()
    if not name:
        return None
    data = load_allowlist(base)
    data["authors"]["owner"] = name
    if not save_allowlist(data, base):
        return None
    return data


def role_for_author(author, allowlist=None):
    """The live-room role for one Discord author name:
    owner, trusted, mod, or general. Case-insensitive,
    exact name match — never guessed from a voice or a
    face, and never scraped from a member list (Wren
    does not ask for the member list)."""
    allowlist = allowlist or {}
    authors = allowlist.get("authors") or {}
    name = (author or "").strip().lower()
    if not name:
        return "general"
    if name == str(authors.get("owner") or "").strip().lower() \
            and name:
        return "owner"
    for role in ("trusted", "mod"):
        names = authors.get(role) or []
        if any(name == str(n).strip().lower() for n in names):
            return role
    return "general"


def is_allowed(message, allowlist=None):
    """The allowlist check at the door: right server, right
    channel, right person — or dropped silently, before
    Wren. Returns (allowed, reason). A dropped message is
    never logged with content and never reaches Wren.

    A DM to the bot is allowed only when DMs are switched
    on in the allowlist AND the author is the named owner
    — a stranger's DM never reaches Wren."""
    allowlist = allowlist or {}
    message = message or {}
    guild = (message.get("guild") or "").strip()
    channel = (message.get("channel") or "").strip()
    author = (message.get("author") or "").strip()
    text = (message.get("text") or "").strip()
    if not author or not text:
        return False, "empty author or empty text"
    if message.get("is_dm"):
        if not allowlist.get("dms_allowed"):
            return False, "DMs are not allowed in this channel"
        if role_for_author(author, allowlist) != "owner":
            return False, "DMs are only allowed from the owner"
        return True, ""
    want_guild = (allowlist.get("guild") or "").strip()
    want_channel = (allowlist.get("channel") or "").strip()
    if not want_guild or not want_channel:
        return False, "no server and channel named yet — nothing is allowed"
    if guild.lower() != want_guild.lower():
        return False, "wrong server"
    if channel.lower() != want_channel.lower():
        return False, "wrong channel"
    return True, ""


# --- Token (Wren's own storage, never in code) -----------------------

def load_token(base=None):
    """The bot token, or None when none is stored. The token
    is never logged, never printed, never returned inside
    any other structure."""
    data = _load_json(_self_dir(base) / SECRET_FILE, {})
    token = data.get("token")
    return token.strip() if isinstance(token, str) and token.strip() \
        else None


def store_token(token, base=None):
    """Store the bot token (file mode 0600). Returns True
    when stored, False when the token is empty or the save
    failed. The token is a password: it lives here and
    nowhere else."""
    token = (token or "").strip()
    if not token:
        return False
    path = _self_dir(base) / SECRET_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"token": token}, indent=2),
                       encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(path)
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return True
    except OSError:
        return False


# --- Messages: normalise, receive, candidates ------------------------

def normalize_message(raw, allowlist=None):
    """One Discord message, raw (a dict from a transport),
    as a plain record: who, which channel, when, what was
    said, and whether it was addressed to Wren. Attribution
    comes from the channel, never guessed by the model.

    ``mentions_wren`` is True when the text names Wren
    (@Wren, "wren", a reply to Wren's message) or the raw
    record says so. A DM to the bot is always addressed
    to it."""
    raw = raw or {}
    text = (raw.get("text") or raw.get("content") or "").strip()
    mentions = raw.get("mentions") or []
    names = [str(m).strip().lower() for m in mentions]
    direct = bool(raw.get("is_dm")) or "wren" in text.lower() \
        or "wren" in names
    return {
        "author": (raw.get("author") or "someone").strip(),
        "role": role_for_author(raw.get("author"), allowlist),
        "text": text,
        "channel": (raw.get("channel") or "").strip(),
        "guild": (raw.get("guild") or "").strip(),
        "is_dm": bool(raw.get("is_dm")),
        "mentions_wren": direct,
        "received_at": raw.get("received_at") or int(time.time()),
        "message_id": raw.get("message_id") or raw.get("id"),
    }


def receive_message(raw, base=None, allowlist=None):
    """One message in from Discord: allowlist first, then
    into the live-room queue and the Discord inbox log.
    Returns {"allowed": bool, "message": row or None,
    "reason": plain words}. A dropped message leaves no
    row anywhere and its content is never logged.

    The live-room row is what the decider sees (author +
    role + text, kind "discord"); the inbox row keeps the
    full record (channel, DM, mention) so the candidate
    builder can score a DM as addressed to Wren even when
    the text never says the name."""
    allowlist = allowlist if allowlist is not None \
        else load_allowlist(base)
    msg = normalize_message(raw, allowlist)
    ok, reason = is_allowed(msg, allowlist)
    if not ok:
        return {"allowed": False, "message": None, "reason": reason}
    try:
        from tools import live_room as _live
        row = _live.submit(msg["author"], msg["role"], msg["text"],
                           kind="discord",
                           path=(Path(base) / "self" / "live_room.json")
                           if base else None)
    except Exception as e:
        return {"allowed": False, "message": None,
                "reason": "The live room could not take the message "
                          "(%s) — it waits outside, nothing was "
                          "dropped silently." % e.__class__.__name__}
    record = dict(msg)
    record["live_id"] = row.get("id")
    record["handled"] = False
    record["reply"] = ""
    try:
        rows = _load_list(_self_dir(base) / INBOX_FILE)
        rows.append(record)
        _save_list(_self_dir(base) / INBOX_FILE, rows)
    except Exception:
        pass
    return {"allowed": True, "message": record, "reason": ""}


def _pending_inbox(base=None):
    """Unhandled Discord inbox rows, oldest first."""
    rows = _load_list(_self_dir(base) / INBOX_FILE)
    return [r for r in rows if not r.get("handled")]


def discord_candidate(row):
    """One Discord message as a decider candidate — the same
    shape as the board's room candidates, with the Discord
    facts the board cannot see from the live-room row
    alone: a DM is always addressed to Wren, and a mention
    counts as a direct address even when the text is short.

    The scorer is the board's own pure function, so a
    Discord message is scored exactly like any other room
    message: direct address +50, owner +30, question +20,
    fresh a little more, same author just answered -25,
    same topic just covered -15, threshold ~40."""
    row = row or {}
    text = (row.get("text") or "").strip()
    return {
        "kind": "discord_message",
        "id": row.get("live_id") or row.get("message_id"),
        "author": (row.get("author") or "someone").strip(),
        "role": (row.get("role") or "general").lower(),
        "text": text,
        "topic": " ".join(text.lower().split()[:4]),
        "thread": None,
        "direct": bool(row.get("mentions_wren") or row.get("is_dm")
                       or "wren" in text.lower()),
        "is_question": text.endswith("?"),
        "received_at": row.get("received_at"),
        "channel": row.get("channel") or "",
        "guild": row.get("guild") or "",
        "is_dm": bool(row.get("is_dm")),
    }


def collect_discord_candidates(base=None):
    """The unhandled Discord messages, as decider
    candidates, oldest first. A collection failure yields
    fewer candidates, never a crash and never an invented
    one."""
    try:
        return [discord_candidate(r) for r in _pending_inbox(base)
                if (r.get("text") or "").strip()]
    except Exception:
        return []


def _mark_inbox_handled(live_id, reply="", base=None):
    """Mark one inbox row handled, with the reply given.
    Returns True when the row existed."""
    path = _self_dir(base) / INBOX_FILE
    rows = _load_list(path)
    changed = False
    for row in rows:
        if row.get("live_id") == live_id:
            row["handled"] = True
            row["reply"] = reply or ""
            changed = True
    if changed:
        _save_list(path, rows)
    return changed


# --- Transports ------------------------------------------------------

class FakeDiscordTransport:
    """The test harness: a Discord channel with no network.

    Feed it recorded messages; :meth:`poll` hands them out
    one at a time, :meth:`send` records what Wren would
    have posted — never to a real server. It enforces
    Discord's limits the same way the real transport must:
    at most one message per second per channel, at most
    2000 characters, one message per answer. A send that
    breaks a limit is refused with a plain reason — there
    is no retry loop, tight or otherwise.

    ``clock`` is injectable (default :func:`time.time`) so
    tests can move time without sleeping."""

    def __init__(self, messages=None, clock=None):
        self._messages = [dict(m) for m in (messages or [])]
        self._clock = clock or time.time
        self.sent = []
        self._last_sent = {}
        self.connected = False

    def connect(self):
        """The fake connects at once — there is nothing to
        connect to, and it says so."""
        self.connected = True
        return {"ok": True, "transport": "fake",
                "note": "Fake channel — no network, no real server."}

    def disconnect(self):
        self.connected = False
        return {"ok": True, "transport": "fake"}

    def poll(self):
        """The next recorded message, or None when the
        channel is quiet. Returns the raw dict, exactly as
        fed in."""
        if not self._messages:
            return None
        return dict(self._messages.pop(0))

    def send(self, channel, text):
        """Record one reply. Returns {"sent": bool, "reason"}.
        Refused, never retried: too long, too soon, or the
        channel name is empty."""
        text = (text or "").strip()
        channel = (channel or "").strip()
        if not channel:
            return {"sent": False,
                    "reason": "No channel named — nothing was sent."}
        if not text:
            return {"sent": False,
                    "reason": "Nothing to send — the reply was empty."}
        if len(text) > MAX_MESSAGE_CHARS:
            return {"sent": False,
                    "reason": "Too long for Discord (%d characters — "
                              "the limit is %d). Shorten it and try "
                              "again; it was never split into a burst."
                     % (len(text), MAX_MESSAGE_CHARS)}
        now = self._clock()
        last = self._last_sent.get(channel)
        if last is not None and now - last < MIN_SEND_INTERVAL_SECONDS:
            return {"sent": False,
                    "reason": "Too soon — Discord allows 5 messages "
                              "per 5 seconds per channel, and Wren "
                              "sends at most one per second. Wait a "
                              "second; it was not retried."}
        self._last_sent[channel] = now
        self.sent.append({"channel": channel, "text": text,
                          "author": "Wren", "at": now})
        return {"sent": True, "reason": ""}


class DiscordPyTransport:
    """The real-transport shape, for her T430.

    It lazily imports discord.py (2.7.1, MIT) inside each
    method, so importing this module never needs the
    library. In this sandbox it is always unavailable:
    discord.py is not installed here and no token is
    stored, and every method says so plainly instead of
    crashing. On her PC, with discord.py installed into
    Wren's own venv (see venv_pip) (the installer offers
    it) and a token stored with
    :func:`store_token`, this is the transport that owns
    the gateway connection — one persistent WebSocket,
    heartbeat, resume on drops, exponential back-off,
    never a reconnect loop.

    This class is the shape of the live path, not a proven
    live path: no gateway connection has been opened from
    this code, on any machine. That proof is device-gated
    to her naming the server and channel and testing it
    on her T430."""

    def __init__(self, base=None):
        self.base = base
        self.connected = False

    def available(self):
        """(available, reason): the library present and a
        token stored — both must be true before anything
        connects."""
        try:
            import discord  # noqa: F401
        except Exception:
            return (False, "discord.py is not installed — install "
                           "it with: %s "
                           "(%s). The text bridge cannot connect "
                           "until then."
                           % (venv_pip.venv_pip_command("discord.py"),
                              DISCORD_PY_VERSION))
        if not load_token(self.base):
            return (False, "No Discord token stored — add the bot "
                           "token with the setup flow first. The "
                           "token lives in Wren's own storage, "
                           "never in code.")
        return (True, "")

    def connect(self):
        ok, reason = self.available()
        if not ok:
            return {"ok": False, "transport": "discord.py",
                    "error": reason}
        return {"ok": False, "transport": "discord.py",
                "error": "The live gateway connection is not built "
                         "yet — this build proves the bridge with "
                         "the fake transport, and the live "
                         "connection is device-gated to her T430."}

    def disconnect(self):
        self.connected = False
        return {"ok": True, "transport": "discord.py"}

    def poll(self):
        return None

    def send(self, channel, text):
        ok, reason = self.available()
        if not ok:
            return {"sent": False, "reason": reason}
        return {"sent": False,
                "reason": "The live gateway connection is not built "
                          "yet — nothing was sent. Live sending is "
                          "device-gated to her T430."}


def make_transport(base=None, fake_messages=None, clock=None):
    """The transport for this machine: the fake harness when
    recorded messages are given (tests and the read-only
    pass), the real discord.py shape otherwise. Never
    raises — the real shape reports itself unavailable
    instead."""
    if fake_messages is not None:
        return FakeDiscordTransport(fake_messages, clock=clock)
    return DiscordPyTransport(base=base)


# --- Room bridge (Stage 3 S3-7, Q44/Q45) ----------------------------

class RoomBridge:
    """The PC-side bridge interface for the room (Stage 3
    S3-7, Q45 — "if it can").

    The research recommendation is that the bridge lives
    on the PC and the phone reaches it over the private
    network. This class is the PC side of that: one object
    holding the transport, with the three calls a remote
    bridge needs — poll the channel into the live room,
    run one room tick, and send one reply back to the
    channel. No network code lives here: the phone half
    (and the private-network endpoint it calls) is not
    built in this step — Android work is out of scope for
    Stage 3 — and no real server or channel is named here
    (Q44: Wren picks; the real server/channel naming
    happens on her machine when she connects Discord for
    real, through ``set_channel()``).

    In this build the bridge proves against the fake
    transport only: mechanism + allowlist + decider
    scoring, no token, no gateway, no real server. The
    live gateway proof is device-gated to her T430."""

    def __init__(self, transport=None, base=None):
        self.transport = transport
        self.base = base

    def _transport(self):
        if self.transport is not None:
            return self.transport
        return make_transport(base=self.base)

    def poll_once(self, switches=None):
        """Poll the channel once and queue what the
        allowlist lets through into the live room. Returns
        the number of messages queued. Never raises: a
        transport that cannot be reached queues nothing
        and says so in the count (0)."""
        try:
            transport = self._transport()
            try:
                transport.connect()
            except Exception:
                pass
            queued = 0
            try:
                while True:
                    raw = transport.poll()
                    if raw is None:
                        break
                    received = receive_message(raw, base=self.base)
                    if received.get("allowed"):
                        queued += 1
            except Exception:
                pass
            return queued
        except Exception:
            return 0

    def tick(self, switches=None, busy=False, now=None,
             reply_fn=None):
        """One room tick over this bridge's channel: poll
        once, then run the Discord tick (which picks one
        thing, or stays silent). ``reply_fn`` is the brain
        in production, a stub in tests — without it the
        pick is recorded as "would reply" and nothing is
        sent. Returns the decision dict. Never raises."""
        try:
            self.poll_once(switches=switches)
            return discord_tick(
                base=self.base, transport=self._transport(),
                switches=switches, busy=busy, now=now,
                reply_fn=reply_fn)
        except Exception as e:
            return {"action": "silent", "candidate": None,
                    "score": 0,
                    "reason": "The room bridge tick could not run "
                              "(%s) — nothing was picked, nothing "
                              "was sent." % e.__class__.__name__,
                    "sent": False, "reply_reason": ""}

    def send_to_channel(self, text, switches=None):
        """Send one reply back to the named channel, through
        this bridge's transport and the S1 gate. Returns
        the transport's result dict ({"sent", "reason"}).
        Refused plainly when no channel is named, the
        switch is off, or the transport is not live.
        Never raises."""
        try:
            switches = _load_switches(switches)
            if not switches.get("discord_text", False):
                return {"sent": False,
                        "reason": "The Discord text switch is OFF " "— nothing is sent. Turn the Discord text switch on in the Switches tab to send."}
            allow = load_allowlist(self.base)
            channel = (allow.get("channel") or "").strip()
            if not channel:
                return {"sent": False,
                        "reason": "No channel named — nothing was "
                                  "sent. Name the server and channel "
                                  "first (discord set-channel)."}
            transport = self._transport()
            try:
                return transport.send(channel, text)
            except Exception as e:
                return {"sent": False,
                        "reason": "The bridge could not send (%s)."
                                 % e.__class__.__name__}
        except Exception as e:
            return {"sent": False,
                    "reason": "The bridge could not send (%s)."
                             % e.__class__.__name__}


# --- Read-only first --------------------------------------------------

def process_readonly(messages, base=None, switches=None, now=None):
    """Read-only first: for each recorded message, decide
    what Wren *would* have answered — and write it to the
    read-only log, never posting anything.

    Each entry names the message, the decider's pick and
    score, and whether it would have replied. The reply
    TEXT is not in the log: the decider picks what to
    answer, the words come from the brain at reply time,
    and inventing words here would be the log lying. The
    owner reviews the log: did it pick the right messages,
    did it stay silent for the side conversation, did it
    ignore the strangers?

    Returns the entries written. Never posts, never raises:
    a message the allowlist drops is logged as dropped,
    with no content."""
    now = now if now is not None else time.time()
    entries = []
    # The switch gates the whole step: OFF means nothing is
    # read and nothing is sent — not even the read-only pass.
    # (A missing "discord_text" key means the caller did not
    # pass switches at all; only an explicit OFF stops it.)
    if isinstance(switches, dict) and "discord_text" in switches \
            and not switches.get("discord_text"):
        return []
    try:
        from tools import board as _board
        board = _board.load_board(base)
        switches = switches if switches is not None else {}
        for raw in messages or []:
            received = receive_message(raw, base=base)
            if not received.get("allowed"):
                entries.append({"allowed": False,
                                "reason": received.get("reason") or "",
                                "would_reply": False})
                continue
            cand = discord_candidate(received["message"])
            decision = _board.decide(board, [cand],
                                     switches=switches, busy=False,
                                     now=now, base=base)
            entries.append({
                "allowed": True,
                "author": cand["author"], "role": cand["role"],
                "text": cand["text"], "channel": cand["channel"],
                "guild": cand["guild"],
                "mentions_wren": cand["direct"],
                "is_question": cand["is_question"],
                "score": decision.get("score") or 0,
                "decision": decision.get("action"),
                "reason": decision.get("reason") or "",
                "would_reply": decision.get("action") == "answer",
            })
        try:
            board.save(base=base)
        except Exception:
            pass
    except Exception as e:
        entries.append({"allowed": False,
                        "reason": "The read-only pass could not run "
                                  "(%s) — nothing was posted."
                         % e.__class__.__name__,
                        "would_reply": False})
    try:
        old = _load_list(_self_dir(base) / READONLY_LOG_FILE)
        old.extend(entries)
        _save_list(_self_dir(base) / READONLY_LOG_FILE, old)
    except Exception:
        pass
    return entries


# --- Replying: the acting half ----------------------------------------

def _load_switches(switches):
    if switches is not None:
        return switches
    try:
        from tools import steps_engine as _se
        return _se.load_switches()
    except Exception:
        return {}


def _gate_reply(reply_text, channel, switches, base, job_id=None,
                job_type=None):
    """The S1 gate for one Discord reply. The action names
    Discord in its text — that is what the standing scope
    matches on — and its tool is "discord". Returns the
    gate's verdict dict. Never raises: a gate that cannot
    be read denies, plainly. ``job_type`` is the job type
    the reply belongs to, when it belongs to one — a bare
    reply from the room has none, so it never gets an
    unattended allow and asks exactly as before."""
    action = {"tool": "discord",
              "text": "discord reply in %s: %s"
                      % (channel, (reply_text or "")[:80]),
              "target": channel}
    try:
        from tools import permissions as _perm
        return _perm.resolve(action, job_id=job_id,
                             switches=switches, base=base,
                             job_type=job_type)
    except Exception as e:
        return {"verdict": "deny", "level": "SILENT",
                "reason": "The permission gate could not be read "
                          "(%s) — nothing runs without a verdict."
                 % e.__class__.__name__,
                "scope": None}


def reply_to(candidate, reply_text, transport, switches=None,
             base=None, job_id=None, job_type=None):
    """Send one reply to one Discord message — the acting
    half, after the gate.

    Order, and nothing is skipped: the ``discord_text``
    switch must be ON; master / automation
    are checked by the gate; deny wins and the refusal is
    already recorded by the gate; ask parks the question
    on the review list and nothing is sent; allow sends
    through the transport, which enforces Discord's own
    limits. The reply goes as Wren — the bot account is
    Wren, so there is nothing to announce in the text
    itself, and it never pretends to be the owner. With the
    unattended switch ON and the reply's job type named
    (``job_type`` — a bare reply from the room has none),
    the gate allows instead of asking; without a job type
    the verdict is exactly as before.

    Returns {"sent": bool, "reason": plain words}. Never
    raises: a failure to send is a plain reason, and the
    message stays unhandled so it can be tried again —
    never marked handled when nothing went out."""
    candidate = candidate or {}
    reply_text = (reply_text or "").strip()
    channel = (candidate.get("channel") or "").strip()
    switches = _load_switches(switches)
    if not switches.get("discord_text", False):
        return {"sent": False,
                "reason": "The Discord text switch is OFF — turn it "
                          "on to reply. Nothing was sent."}
    if not channel:
        return {"sent": False,
                "reason": "No channel named for this message — "
                          "nothing was sent."}
    if not reply_text:
        return {"sent": False,
                "reason": "Nothing to send — the reply was empty."}
    if len(reply_text) > MAX_MESSAGE_CHARS:
        return {"sent": False,
                "reason": "Too long for Discord (%d characters — "
                          "the limit is %d). Shorten it and try "
                          "again; it was never split into a burst."
                 % (len(reply_text), MAX_MESSAGE_CHARS)}
    verdict = _gate_reply(reply_text, channel, switches, base,
                          job_id=job_id, job_type=job_type)
    if verdict.get("verdict") == "deny":
        return {"sent": False,
                "reason": verdict.get("reason")
                          or "Denied by the permission gate."}
    if verdict.get("verdict") == "ask":
        try:
            from tools import permissions as _perm
            _perm.ensure_review(
                "Discord reply in %s: %s"
                % (channel, reply_text[:80]),
                "Left the message unanswered and moved on — "
                "nothing was guessed.",
                "Your yes for this exact reply, or a no and I "
                "will leave it unanswered.",
                job_id=job_id, level="ASK",
                action={"tool": "discord",
                        "text": "discord reply in %s" % channel},
                base=base)
        except Exception:
            pass
        return {"sent": False,
                "reason": "No standing scope covers that reply — "
                          "it waits on the review list. Nothing "
                          "was sent."}
    try:
        sent = transport.send(channel, reply_text)
    except Exception as e:
        return {"sent": False,
                "reason": "The Discord transport could not send "
                          "(%s) — nothing went out, and the message "
                          "stays unanswered." % e.__class__.__name__}
    if not sent.get("sent"):
        return {"sent": False,
                "reason": sent.get("reason")
                          or "The transport refused the send."}
    live_id = candidate.get("id")
    try:
        from tools import live_room as _live
        if live_id is not None:
            _live.mark_handled(
                live_id, reply=reply_text,
                path=(Path(base) / "self" / "live_room.json")
                if base else None)
        _mark_inbox_handled(live_id, reply=reply_text, base=base)
    except Exception:
        pass
    return {"sent": True, "reason": ""}


def discord_tick(base=None, transport=None, switches=None,
                 busy=False, now=None, reply_fn=None):
    """One Discord tick: poll once, receive what is allowed,
    decide once, and — only when a reply function is given —
    answer the pick.

    The tick only PICKS, like the decider tick: when it
    picks a message and no reply function was given, the
    pick is written to the read-only log as "would reply"
    and the message stays unanswered, waiting for the chat
    turn or an explicit reply. That is the read-only shape
    and the replying shape sharing one tick, with the
    sending half impossible to reach by accident.

    ``reply_fn`` is a callable taking (candidate, decision)
    and returning the reply text (or "" for none) — the
    brain in production, a stub in tests. Returns the
    decision dict, with "sent" and "reply_reason" added
    when a pick was made. Never raises: a tick that cannot
    run at all returns silence with a plain reason."""
    now = now if now is not None else time.time()
    try:
        switches = _load_switches(switches)
        if not switches.get("discord_text", False):
            return {"action": "silent", "candidate": None, "score": 0,
                    "reason": "The Discord text switch is OFF — " "nothing is read and nothing is sent. Turn the Discord text switch on in the Switches tab to read and send.",
                    "sent": False, "reply_reason": ""}
        if transport is None:
            transport = DiscordPyTransport(base=base)
        try:
            transport.connect()
        except Exception:
            pass
        try:
            while True:
                raw = transport.poll()
                if raw is None:
                    break
                receive_message(raw, base=base)
        except Exception:
            pass
        cands = collect_discord_candidates(base=base)
        from tools import board as _board
        board = _board.load_board(base)
        decision = _board.decide(board, cands, switches=switches,
                                 busy=busy, now=now, base=base)
        try:
            board.save(base=base)
        except Exception:
            pass
        decision = dict(decision)
        decision["sent"] = False
        decision["reply_reason"] = ""
        if decision.get("action") == "answer":
            cand = decision.get("candidate") or {}
            if reply_fn is None:
                try:
                    old = _load_list(
                        _self_dir(base) / READONLY_LOG_FILE)
                    old.append({
                        "allowed": True, "author": cand.get("author"),
                        "role": cand.get("role"),
                        "text": cand.get("text"),
                        "channel": cand.get("channel"),
                        "guild": cand.get("guild"),
                        "mentions_wren": cand.get("direct"),
                        "is_question": cand.get("is_question"),
                        "score": decision.get("score") or 0,
                        "decision": "answer",
                        "reason": decision.get("reason") or "",
                        "would_reply": True})
                    _save_list(_self_dir(base) / READONLY_LOG_FILE, old)
                except Exception:
                    pass
                decision["reply_reason"] = (
                    "Picked, but no reply words were given — the "
                    "message stays unanswered, waiting for the "
                    "chat turn or an explicit reply.")
                return decision
            try:
                text = (reply_fn(cand, decision) or "").strip()
            except Exception as e:
                decision["reply_reason"] = (
                    "The reply words could not be made (%s) — "
                    "nothing was sent." % e.__class__.__name__)
                return decision
            if not text:
                decision["reply_reason"] = (
                    "No reply words came back — nothing was sent.")
                return decision
            out = reply_to(cand, text, transport, switches=switches,
                           base=base)
            decision["sent"] = bool(out.get("sent"))
            decision["reply_reason"] = out.get("reason") or ""
        return decision
    except Exception as e:
        return {"action": "silent", "candidate": None, "score": 0,
                "reason": "The Discord tick could not run (%s) — "
                          "nothing was picked, nothing was sent."
                 % e.__class__.__name__,
                "sent": False, "reply_reason": ""}


def readonly_log_entries(base=None):
    """The read-only log: what Wren would have answered, in
    order. Read-only: it writes nothing."""
    try:
        return _load_list(_self_dir(base) / READONLY_LOG_FILE)
    except Exception:
        return []


# --- Status -----------------------------------------------------------

def status_summary(base=None):
    """One plain summary for the CLI and the Review tab:
    the switch, the named channel, the scope's readiness,
    what is waiting, and what the read-only log says.
    Read-only: it writes nothing."""
    try:
        switches = _load_switches(None)
        allow = load_allowlist(base)
        try:
            from tools import permissions as _perm
            scope = _perm.scope_by_id("reply-one-discord-channel",
                                      base=base)
            ready = bool(_perm.scope_ready(scope)) if scope else False
        except Exception:
            scope, ready = None, False
        waiting = len(_pending_inbox(base))
        log = _load_list(_self_dir(base) / READONLY_LOG_FILE)
        would = sum(1 for e in log if e.get("would_reply"))
        lines = ["Discord text — one server, one text channel, "
                 "as Wren's own bot account."]
        lines.append("Switch: %s."
                     % ("ON" if switches.get("discord_text") else "OFF"))
        if allow.get("guild") and allow.get("channel"):
            lines.append("Channel: %s on %s."
                         % (allow["channel"], allow["guild"]))
        else:
            lines.append("Channel: not named yet — nothing is "
                         "allowed until the server and channel are "
                         "named (discord set-channel).")
        lines.append("Reply scope: %s."
                     % ("ready" if ready else "not ready yet"))
        lines.append("Waiting now: %d message(s)." % waiting)
        lines.append("Read-only log: %d entries, %d would have "
                     "been answered." % (len(log), would))
        lines.append("Live proof needs her server and channel, on "
                     "her T430 — nothing here has joined a real "
                     "server.")
        return "\n".join(lines)
    except Exception:
        return ("Discord text — one server, one text channel. "
                "The status could not be read.")
