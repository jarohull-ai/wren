"""Remote access — Wren PC (Stage 5, S5).

Remote means BOTH (Bunny, Nov 12 ~02:55 CST): (a) the owner
messages Wren from her phone and it runs things on the home
PC, and (b) at-the-PC only, with scheduled work while she is
away. This step builds (a) — the private trigger — and the
tiny local page that drives it. Meaning (b) already exists:
the Tier C daemon (Stage 4 S8) runs scheduled work while
nobody is home; this step does not rebuild it, it only shows
it on the page.

The shape, from the plan, exactly — no more, no less:

- The mesh. Tailscale private mesh between her devices only;
  no open ports, no public endpoints. The endpoint binds to
  the tailnet IP only (or loopback, for local-only use) —
  never 0.0.0.0, never a public address. Token-auth on every
  request. Every trigger logged. The master switch kills the
  listener itself, not just the jobs — the kill is verified
  by a refused connection after the kill, not by a log line
  saying it died.
- The trigger. A remote trigger runs a Tier B one-shot on the
  home PC: an already-approved, unfinished job of the named
  job type, run once through the steps engine (used, never
  rebuilt). Remote cannot invent work — no approved job for
  that type, no run. Every trigger passes the S1 permission
  gate first, with the job type named, so the unattended
  switch is the allow exactly as it is everywhere else.
- The earning level is a RECORD, never a gate (Bunny, Nov 11
  ~23:57 CST — the earning gate was removed; S2 was built
  record-only the same way). The trigger reports the job
  type's level in its result and its log line, and never
  refuses on it: a level-0 type with the unattended switch
  ON runs, exactly like any other named type. The plan's
  S5 text (written Nov 11, before the correction) says a
  trigger "may only run a job type that has already earned
  level 4" — that line is superseded by the correction, and
  the tests assert the corrected behaviour. resolve() is
  never touched here.
- The phone as Wren's remote. A tiny local web page (stdlib
  http.server, tailnet + loopback only, never the public
  internet) showing tasks, the last run report, and a "run
  this job" button; the phone opens it in a browser over
  Tailscale. The page has a stop control (end the remote
  session from the phone, not just by closing the browser)
  and a wake control. Someone sitting at the PC can always
  see a remote session: the session state is written to a
  file the GUI reads for its indicator, and the owner ends
  it from the PC with the master switch or remote stop.
  A remote job that is running stops between steps, never
  mid-step.
- Wake-on-LAN. The phone sends the PC's magic packet so the
  PC can be asleep and still be woken for a job — Ethernet
  only, BIOS + "Wake on Magic Packet" enabled once by hand.
  Wi-Fi wake is unreliable and is not promised. If the PC
  does not support it, remote-while-asleep does not exist,
  and the honest answer is "the PC has to be awake" — not
  a software workaround.
- The token shape. Token store, rotation, what happens on a
  leak: the token lives in self/remote_token.json (0600,
  never logged, never printed, never synced — it matches
  sync's secret patterns). A leak means rotate: the old
  token dies instantly. Revoke deletes it, and the endpoint
  refuses everything until a new one is generated.
- No silent fallback if the tailnet is down. If the mesh is
  unreachable, the page and the status say so plainly. The
  endpoint never falls back to the public internet, and it
  never pretends the job ran. A configured address that is
  not a tailnet address (and not loopback) is refused at
  config time, not at request time.
- Phone lost or stolen (Bunny, Nov 12 ~02:55 CST): "Hopefully
  the owner has a password on it that's not our problem."
  The owner's device password is the protection — there is
  NO Wren-side phone-revocation mechanism, by her word.
  Token rotation above is the leak response for the endpoint
  token, not a phone revocation.

What is real in this build, and what is not:

- REAL and proven here: the tailnet-address check, the token
  store/rotation/revocation, the trigger through the gate
  (allow/ask/deny, record-only level), the approved-job-only
  rule, the trigger log (token never in it), the session
  state, the listener lifecycle on a real socket (start,
  stop, refused connection after the kill), the tiny page
  (tasks, report, run/stop/wake controls), the magic packet
  (bytes exact, proven through an injected socket — the
  sandbox refuses every real UDP sendto, so the live send
  is device-gated), and the Telegram run-command hook
  (owner only, exact "run <job-type>" form).
- NOT proven here: a live trigger from her phone to the home
  PC. The sandbox Tailscale client joins as a client only —
  it makes outgoing connections, accepts none, hosts
  nothing. The listener cannot be proven live here, and
  neither can Wake-on-LAN. The device gate (her phone + her
  PC + her home network) is the whole proof, and nothing
  else counts. That is a property of the test environment,
  not a defect in the design.

Hard lines that do not bend: password entry always needs a
human — Wren never holds her admin password, never
auto-answers UAC/sudo. RDP/RustDesk is for the owner to
look at the screen herself, never for Wren to drive it.
No self-hosted email. No Wi-Fi wake promised. No caps
(Bunny, Nov 12 ~05:56 CST — no caps at all, Wren decides
for itself when enough is enough): there is no cap on how
many remote triggers may run in a day, no per-type limit,
no backstop. Ask-or-lookup (Bunny, Nov 12 ~15:31 CST):
the tailnet IP, the port, and the PC's MAC are named by
the owner, by hand (remote config) — nothing about
them is guessed or set permanently from changeable
information; if they are not known, Wren asks, and if the
owner does not know, it looks the address up from the
machine's own Tailscale state instead of inventing one.

No biometrics anywhere in this step: the trigger knows the
owner by the Telegram allowlist (her named account) and by
the endpoint token — never by a face or a voice.
"""

import hashlib
import hmac
import html
import json
import re
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

TOKEN_FILE = "remote_token.json"
CONFIG_FILE = "remote_config.json"
LOG_FILE = "remote_log.jsonl"
SESSION_FILE = "remote_session.json"
# A stop request, written by remote stop or the phone's Stop
# control, read by whatever process owns the listener (the
# GUI tick, or a foreground remote start loop). The listener
# never restarts itself, so a stop from anywhere reaches a
# listener started anywhere — the same shape as the daemon's
# revocation record.
STOP_FILE = "remote_stop.json"

DEFAULT_PORT = 8765
WOL_PORT = 9

# Tailscale addresses live in 100.64.0.0/10 (CGNAT) — the same
# shape as tools/sync.py's TAILNET_RE, copied so this module
# does not depend on sync's private helper. Anything outside
# that range is not a Tailscale address and is refused.
TAILNET_RE = re.compile(
    r"^100\.(6[4-9]|[7-9][0-9]|1[0-1][0-9]|12[0-7])"
    r"\.([0-9]{1,3})\.([0-9]{1,3})$")

MAC_RE = re.compile(
    r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")

# The Telegram run command, exact form only: "run <job-type>".
# Natural language ("run the morning briefing, please") is an
# ordinary message, never a trigger — a trigger must be
# unmistakable in chat, or a chat sentence could run a job.
RUN_COMMAND_RE = re.compile(
    r"^run\s+([A-Za-z0-9][A-Za-z0-9_-]*)\s*$", re.IGNORECASE)

# The job type in a run command is a slug, never a sentence.
_JOB_TYPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _self_dir(base=None):
    return Path(base) / "self" if base else SELF_DIR


def _load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


def _save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True),
                   encoding="utf-8")
    tmp.replace(path)


def _save_secret(path, data):
    """Write a secret file, 0600, never through a temp file that
    lingers with wider permissions."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True),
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


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_switches(switches):
    """A switches dict, a callable returning one (the GUI
    passes a live reader), or None to load from the tree.
    Never raises."""
    if callable(switches):
        try:
            return switches() or {}
        except Exception:
            return {}
    if isinstance(switches, dict):
        return switches
    try:
        from tools import steps_engine as _se
        return _se.load_switches()
    except Exception:
        return {}


# --- Addresses --------------------------------------------------------


def is_tailnet_ip(ip):
    """True when the address is a Tailscale address
    (100.64.0.0/10). Anything else is not a tailnet address
    and is refused."""
    if not isinstance(ip, str):
        return False
    ip = ip.strip()
    if not TAILNET_RE.match(ip):
        return False
    parts = ip.split(".")
    try:
        return all(0 <= int(p) <= 255 for p in parts[2:])
    except ValueError:
        return False


def is_loopback_ip(ip):
    return isinstance(ip, str) and ip.strip() in ("127.0.0.1", "::1")


def is_allowed_bind(ip):
    """The only addresses the endpoint ever binds: a tailnet
    address, or loopback for local-only use. 0.0.0.0, a public
    address, and anything else are refused."""
    return is_tailnet_ip(ip) or is_loopback_ip(ip)


# --- Config -----------------------------------------------------------


def load_config(base=None):
    """The remote config, or {} when nothing is configured.
    Never raises."""
    return _load_json(_self_dir(base) / CONFIG_FILE, {})


def save_config(tailnet_ip, port=None, mac=None, base=None):
    """Name the tailnet IP (and, optionally, the port and the
    PC's MAC for Wake-on-LAN) — by hand, never guessed.
    Returns {"ok", "config"} or {"ok": False, "reason"}.
    A bad address, a bad port, or a bad MAC is refused with
    the reason, and nothing is written. Never raises."""
    tailnet_ip = (tailnet_ip or "").strip()
    if not tailnet_ip:
        return {"ok": False,
                "reason": "No tailnet address given — name the PC's "
                          "Tailscale address: remote config <tailnet-ip>."}
    if not is_allowed_bind(tailnet_ip):
        return {"ok": False,
                "reason": ("%s is not a Tailscale address (100.64.0.0/10) "
                           "and not loopback — the endpoint never binds "
                           "a public address or 0.0.0.0. Use the PC's "
                           "Tailscale address, from the Tailscale app.")
                           % tailnet_ip}
    cfg = load_config(base)
    cfg["tailnet_ip"] = tailnet_ip
    if port is not None:
        try:
            port = int(port)
        except (TypeError, ValueError):
            return {"ok": False,
                    "reason": "The port must be a number (1-65535)."}
        if not 1 <= port <= 65535:
            return {"ok": False,
                    "reason": "The port must be between 1 and 65535."}
        cfg["port"] = port
    if mac is not None:
        mac = (mac or "").strip()
        if mac and not MAC_RE.match(mac):
            return {"ok": False,
                    "reason": ("%s is not a MAC address — use six pairs "
                               "like AA:BB:CC:DD:EE:FF, from the PC's "
                               "network settings.") % mac}
        if mac:
            cfg["mac"] = mac.upper()
    cfg.setdefault("port", DEFAULT_PORT)
    try:
        _save_json(_self_dir(base) / CONFIG_FILE, cfg)
    except Exception as e:
        return {"ok": False,
                "reason": "The config could not be written (%s)."
                          % e.__class__.__name__}
    return {"ok": True, "config": dict(cfg)}


def config_status(base=None):
    """Plain words about what is configured and what is
    missing. Never raises."""
    cfg = load_config(base)
    if not cfg.get("tailnet_ip"):
        return ("Remote access is not configured yet — name the PC's "
                "Tailscale address first: remote config <tailnet-ip>. "
                "Nothing is guessed; without an address the endpoint "
                "cannot start.")
    lines = ["Tailnet address: %s." % cfg["tailnet_ip"]]
    lines.append("Port: %s." % cfg.get("port", DEFAULT_PORT))
    if cfg.get("mac"):
        lines.append("Wake-on-LAN MAC: %s (Ethernet only — Wi-Fi wake "
                     "is not promised)." % cfg["mac"])
    else:
        lines.append("Wake-on-LAN MAC: not set — the PC cannot be "
                     "woken while asleep until its MAC is named "
                     "(remote config <tailnet-ip> <port> <mac>). The "
                     "PC has to be awake until then.")
    return " ".join(lines)


# --- Token ------------------------------------------------------------


def _token_path(base=None):
    return _self_dir(base) / TOKEN_FILE


def _read_token(base=None):
    try:
        data = json.loads(_token_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    token = data.get("token")
    return token if isinstance(token, str) and token else None


def token_status(base=None):
    """Whether a token exists, and when it was made — never
    the token itself. Never raises."""
    try:
        data = json.loads(_token_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"has_token": False, "created": None, "rotated": None}
    if not isinstance(data, dict) or not data.get("token"):
        return {"has_token": False, "created": None, "rotated": None}
    return {"has_token": True,
            "created": data.get("created"),
            "rotated": data.get("rotated")}


def generate_token(base=None):
    """Make the endpoint token (or return whether one already
    exists). The value is returned ONCE, to the owner, to put
    on her phone — it is never logged, never printed anywhere
    else, and never written to any file but the 0600 store.
    Returns {"ok", "token"} or {"ok": False, "reason"}.
    Never raises."""
    existing = _read_token(base)
    if existing:
        return {"ok": False,
                "reason": "A token already exists — use remote token "
                          "rotate to replace it, or remote token revoke "
                          "to delete it. The existing token is never "
                          "shown again."}
    token = secrets.token_urlsafe(32)
    try:
        _save_secret(_token_path(base),
                     {"token": token, "created": _now(),
                      "rotated": None})
    except Exception as e:
        return {"ok": False,
                "reason": "The token could not be written (%s)."
                          % e.__class__.__name__}
    return {"ok": True, "token": token}


def rotate_token(base=None):
    """Replace the token: the old one dies instantly. Returns
    {"ok", "token"} — the new value, once — or
    {"ok": False, "reason"}. Never raises."""
    token = secrets.token_urlsafe(32)
    try:
        _save_secret(_token_path(base),
                     {"token": token, "created": _now(),
                      "rotated": _now()})
    except Exception as e:
        return {"ok": False,
                "reason": "The token could not be written (%s)."
                          % e.__class__.__name__}
    return {"ok": True, "token": token}


def revoke_token(base=None):
    """Delete the token: the endpoint refuses everything until
    a new one is generated. Returns {"ok", "reason"}.
    Never raises."""
    try:
        _token_path(base).unlink()
    except FileNotFoundError:
        return {"ok": True,
                "reason": "No token existed — nothing to revoke."}
    except OSError as e:
        return {"ok": False,
                "reason": "The token could not be deleted (%s)."
                          % e.__class__.__name__}
    return {"ok": True,
            "reason": "Token revoked — the endpoint refuses every "
                      "request until a new token is generated "
                      "(remote token new)."}


def check_token(candidate, base=None):
    """True only when the candidate matches the stored token.
    Constant-time comparison; a missing store or a missing
    candidate is False, never an error. Never raises, and
    never logs the value."""
    if not isinstance(candidate, str) or not candidate:
        return False
    stored = _read_token(base)
    if not stored:
        return False
    try:
        return hmac.compare_digest(candidate, stored)
    except Exception:
        return False


# --- Trigger log ------------------------------------------------------


def log_trigger(entry, base=None):
    """Append one trigger attempt to the log. The entry never
    carries a token value — a caller that passes one is a bug,
    and the value is stripped here, not trusted to the caller.
    Never raises."""
    entry = dict(entry or {})
    entry.pop("token", None)
    entry["time"] = entry.get("time") or _now()
    try:
        path = _self_dir(base) / LOG_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
    except Exception:
        pass


def read_log(base=None, limit=20):
    """The last trigger attempts, newest first. Never raises."""
    try:
        lines = (_self_dir(base) / LOG_FILE).read_text(
            encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines[-limit:]):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


# --- Session ----------------------------------------------------------


def session_status(base=None):
    """The remote session, as the PC sees it: whether Wren is
    being driven remotely right now, from where, since when,
    and what ran last. Never raises."""
    data = _load_json(_self_dir(base) / SESSION_FILE, {})
    if not data.get("active"):
        return {"active": False, "source": None, "started": None,
                "last_trigger": None, "last_job_type": None}
    return {"active": True,
            "source": data.get("source"),
            "started": data.get("started"),
            "last_trigger": data.get("last_trigger"),
            "last_job_type": data.get("last_job_type")}


def session_line(base=None):
    """One plain line for the PC indicator and the CLI: what
    someone sitting at the PC needs to see. Never raises."""
    st = session_status(base)
    if not st["active"]:
        return "No remote session — nobody is driving Wren remotely."
    line = ("REMOTE SESSION ACTIVE — via %s since %s"
            % (st["source"] or "remote", st["started"] or "?"))
    if st.get("last_job_type"):
        line += ", last job: %s" % st["last_job_type"]
    return line + ". End it from the phone (Stop) or here " \
        "(remote stop, or the master switch)."


def start_session(source, base=None):
    """Mark a remote session active. Never raises."""
    try:
        _save_json(_self_dir(base) / SESSION_FILE,
                   {"active": True, "source": source,
                    "started": _now(), "last_trigger": _now(),
                    "last_job_type": None})
    except Exception:
        pass


def touch_session(job_type, base=None):
    """Record the last trigger inside an active session.
    Never raises."""
    try:
        data = _load_json(_self_dir(base) / SESSION_FILE, {})
        if not data.get("active"):
            return
        data["last_trigger"] = _now()
        data["last_job_type"] = job_type
        _save_json(_self_dir(base) / SESSION_FILE, data)
    except Exception:
        pass


def stop_session(base=None):
    """End the remote session. Returns True when one was
    active. Never raises."""
    was = session_status(base).get("active", False)
    try:
        _save_json(_self_dir(base) / SESSION_FILE,
                   {"active": False, "source": None, "started": None,
                    "last_trigger": None, "last_job_type": None})
    except Exception:
        pass
    return bool(was)


def stop_requested(base=None):
    """True when a stop was requested (by remote stop or the
    phone's Stop control) and not yet acted on. Never
    raises."""
    try:
        data = json.loads((_self_dir(base) / STOP_FILE).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(data, dict) and data.get("requested"))


def clear_stop_request(base=None):
    """Clear a stop request after acting on it. Never
    raises."""
    try:
        (_self_dir(base) / STOP_FILE).unlink()
    except OSError:
        pass


def _write_stop_request(base=None, source=""):
    try:
        _save_json(_self_dir(base) / STOP_FILE,
                   {"requested": True, "time": _now(),
                    "source": source})
    except Exception:
        pass


# --- The trigger ------------------------------------------------------

# The stop event for the remote job running right now, if any.
# Set by request_stop(): the engine stops between steps, never
# mid-step, and the session ends with it.
_current_stop_event = None


def request_stop(base=None, source=""):
    """End the remote session and ask a running remote job to
    stop between steps — and write the stop request, so a
    listener owned by another process (the GUI, or a
    foreground remote start loop) stops on its next check.
    Returns {"session_was_active", "job_was_running"}.
    Never raises."""
    global _current_stop_event
    was = stop_session(base)
    _write_stop_request(base, source=source)
    running = False
    if _current_stop_event is not None:
        _current_stop_event.set()
        running = True
    return {"session_was_active": bool(was), "job_was_running": running}


def _gates(switches):
    """The three switches the listener and the trigger both
    need. Returns a plain reason when one is off, else None.
    The listener being dead is enforced in
    ensure_listener/start, not here."""
    if not switches.get("remote_access", False):
        return ("The remote access switch is OFF — turn it on to "
                "trigger jobs remotely. Nothing ran.")
    if not switches.get("master", True):
        return "The master switch is OFF — nothing runs. Turn the Master switch on in the Switches tab."
    if not switches.get("automation", False):
        return ("The automation switch is OFF — turn it on to run "
                "jobs. Nothing ran.")
    return None


def trigger_job(job_type, source, switches=None, base=None,
                executor=None, jobs_dir=None, runs_dir=None,
                projects_dir=None):
    """Run one Tier B one-shot, remotely triggered.

    Order, and nothing is skipped: the three remote switches
    (remote_access + master + automation) must all be ON; the
    job type must be named; an already-approved, unfinished
    job of that type must exist — remote cannot invent work;
    the S1 permission gate decides with the job type named;
    only an allow runs the job, once, through the steps
    engine (used, never rebuilt); the run is recorded for
    trust and the report comes back.

    The earning level is reported, never enforced: a level-0
    type with the unattended switch ON runs, exactly like
    any other named type (Bunny, Nov 11 ~23:57 CST — the
    earning gate was removed). resolve() is never touched
    here, and no level check exists in this function.

    Returns {"ran", "verdict", "level", "level_name",
    "job_type", "source", "report_path", "reason"}. Never
    raises: a trigger that cannot run is a plain refusal,
    logged, with nothing executed."""
    global _current_stop_event
    switches = _load_switches(switches)
    job_type = (job_type or "").strip()
    result = {"ran": False, "verdict": "refused", "level": 0,
              "level_name": "", "job_type": job_type,
              "source": source, "report_path": None, "reason": ""}
    try:
        from tools import earning as _earning
        level = _earning.level_for(job_type or "plan", base=base)
    except Exception:
        level = 0
    result["level"] = level
    try:
        from tools import earning as _earning
        result["level_name"] = _earning.level_name(level)
    except Exception:
        result["level_name"] = "%d — draft" % level

    def _refuse(reason, verdict="refused"):
        result["verdict"] = verdict
        result["reason"] = reason
        log_trigger({"source": source, "job_type": job_type,
                     "verdict": verdict, "level": level,
                     "reason": reason}, base=base)
        return result

    blocked = _gates(switches)
    if blocked:
        return _refuse(blocked)
    if not job_type or not _JOB_TYPE_RE.match(job_type):
        return _refuse("Name a job type to run, one word — "
                       "for example: run morning-briefing.")
    # An approved, unfinished job of that type must exist:
    # remote cannot invent work, and a plan that was never
    # approved never runs, here or anywhere else.
    try:
        from tools import steps_engine as _se
        jdir = jobs_dir
        if jdir is None and base:
            jdir = Path(base) / "self" / "steps_jobs"
        jobs = _se.find_unfinished_jobs(jobs_dir=jdir,
                                        project=job_type)
    except Exception:
        jobs = []
    if not jobs:
        return _refuse("No approved, unfinished job for '%s' — "
                       "approve a plan for it first, and run it "
                       "only after she says go. Nothing ran."
                       % job_type)
    job = jobs[0]
    # The S1 gate, with the job type named: deny wins, ask
    # parks the question and runs nothing, allow runs.
    try:
        from tools import permissions as _perm
        verdict = _perm.resolve(
            {"tool": "remote",
             "text": "remote trigger: run %s" % job_type,
             "target": job_type},
            switches=switches, base=base, job_type=job_type)
    except Exception as e:
        return _refuse("The permission gate could not be read "
                       "(%s) — nothing runs without a verdict."
                       % e.__class__.__name__, verdict="denied")
    if verdict.get("verdict") == "deny":
        return _refuse(verdict.get("reason")
                       or "Denied by the permission gate.",
                       verdict="denied")
    if verdict.get("verdict") == "ask":
        try:
            from tools import permissions as _perm
            _perm.ensure_review(
                "Remote trigger: run %s (%s)" % (job_type, source),
                "Left the job unrun and moved on — nothing was "
                "guessed, nothing ran.",
                "Your yes for this remote trigger, or a no and "
                "it stays unrun.",
                job_id=job.get("id"), level="ASK",
                action={"tool": "remote",
                        "text": "remote trigger: run %s" % job_type},
                base=base)
        except Exception:
            pass
        return _refuse("That needs your yes first — it is waiting "
                       "on the review list, and nothing ran. (%s)"
                       % (verdict.get("reason") or ""),
                       verdict="asked")
    # Allowed: run the one-shot, once. The stop event lets
    # the owner end it between steps, never mid-step.
    stop_event = threading.Event()
    _current_stop_event = stop_event
    try:
        from tools import steps_engine as _se
        rdir = runs_dir
        if rdir is None and base:
            rdir = Path(base) / "runs"
        pdir = projects_dir
        if pdir is None and base:
            pdir = Path(base) / "projects"
        rep = _se.run_job(job, executor=executor,
                          switches=switches, stop_event=stop_event,
                          jobs_dir=jdir, runs_dir=rdir,
                          projects_dir=pdir,
                          permissions_base=base)
    except Exception as e:
        return _refuse("The job could not run (%s) — nothing "
                       "was left half-done." % e.__class__.__name__,
                       verdict="error")
    finally:
        _current_stop_event = None
    try:
        from tools import permissions as _perm
        noted = _perm.note_job_report(rep, job, base=base)
        clean = bool(noted.get("clean"))
    except Exception:
        clean = not bool(rep.get("error"))
    try:
        from tools import earning as _earning
        _earning.record_remote_run(job_type, clean, base=base)
        level = _earning.level_for(job_type, base=base)
        result["level"] = level
        result["level_name"] = _earning.level_name(level)
    except Exception:
        pass
    start_session(source, base=base)
    touch_session(job_type, base=base)
    result["ran"] = True
    result["verdict"] = "allowed"
    result["report_path"] = rep.get("report_path")
    result["reason"] = ("Ran '%s' remotely (%s). Report: %s."
                       % (job_type, result["level_name"],
                          rep.get("report_path") or "no report file"))
    log_trigger({"source": source, "job_type": job_type,
                 "verdict": "allowed", "level": level,
                 "reason": result["reason"]}, base=base)
    return result


def parse_run_command(text):
    """The job type in an exact "run <job-type>" command, or
    None. Natural language is never a trigger. Never raises."""
    try:
        m = RUN_COMMAND_RE.match((text or "").strip())
    except Exception:
        return None
    return m.group(1) if m else None


def list_remote_tasks(base=None, jobs_dir=None):
    """The unfinished, approved jobs a remote trigger could
    run, grouped by job type — for the page and the CLI.
    Never raises."""
    try:
        from tools import steps_engine as _se
        jdir = jobs_dir
        if jdir is None and base:
            jdir = Path(base) / "self" / "steps_jobs"
        jobs = _se.find_unfinished_jobs(jobs_dir=jdir)
    except Exception:
        return []
    out = []
    for job in jobs:
        steps = job.get("steps") or []
        done = sum(1 for s in steps if s.get("status") == "done")
        out.append({"job_type": job.get("project") or "plan",
                    "task": job.get("task_text") or "",
                    "steps_done": done, "steps_total": len(steps),
                    "status": job.get("status")})
    return out


# --- Wake-on-LAN ------------------------------------------------------


def parse_mac(mac):
    """A MAC address as 6 bytes, or None. Never raises."""
    try:
        mac = (mac or "").strip()
        if not MAC_RE.match(mac):
            return None
        return bytes(int(part, 16)
                     for part in re.split(r"[:-]", mac))
    except Exception:
        return None


def build_magic_packet(mac):
    """The Wake-on-LAN magic packet: 6 x 0xFF, then the MAC
    sixteen times. Returns bytes, or None for a bad MAC.
    Never raises."""
    raw = parse_mac(mac)
    if raw is None or len(raw) != 6:
        return None
    return b"\xff" * 6 + raw * 16


def send_magic_packet(mac, broadcast="255.255.255.255", port=WOL_PORT,
                      sock=None):
    """Send the magic packet. Returns {"ok", "reason"}. The
    socket is injectable so tests can prove the bytes arrive
    without touching a real network. Never raises."""
    packet = build_magic_packet(mac)
    if packet is None:
        return {"ok": False,
                "reason": "That is not a MAC address — use six pairs "
                          "like AA:BB:CC:DD:EE:FF."}
    own = sock is None
    try:
        if own:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            # The broadcast flag is only for a broadcast
            # destination (255.255.255.255 or a directed
            # broadcast ending in .255). A unicast send does
            # not need it, and setting it for one is refused
            # in some environments — the sandbox refuses it.
            if broadcast.strip().endswith(".255"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast, port))
        return {"ok": True,
                "reason": "Magic packet sent — Ethernet only, and "
                          "Wake on Magic Packet must be enabled in "
                          "the PC's BIOS. Wi-Fi wake is not promised: "
                          "if the PC does not wake, it has to be awake."}
    except Exception as e:
        return {"ok": False,
                "reason": "The magic packet could not be sent (%s)."
                          % e.__class__.__name__}
    finally:
        if own and sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def wake_pc(base=None, broadcast="255.255.255.255"):
    """Wake the home PC with the configured MAC. No MAC
    configured means a plain refusal naming what is missing
    — the address is never guessed. Returns {"ok", "reason"}.
    Never raises."""
    mac = (load_config(base).get("mac") or "").strip()
    if not mac:
        return {"ok": False,
                "reason": "No Wake-on-LAN MAC is configured — name "
                          "it first: remote config <tailnet-ip> <port> "
                          "<mac>. Without it, the PC has to be awake."}
    return send_magic_packet(mac, broadcast=broadcast)


# --- The endpoint -----------------------------------------------------


def _esc(text):
    return html.escape(str(text or ""), quote=True)


def render_page(endpoint, base=None):
    """The tiny local page: tasks, the last run report, and
    run/stop/wake controls. Served only to a token-authenticated
    request, so the token travels as a hidden field in the
    forms — the page is never reachable without the token in
    the first place. The token value is never logged."""
    st = endpoint.status()
    tasks = list_remote_tasks(base=base)
    log = read_log(base=base, limit=5)
    token = endpoint._token_for_page()
    rows = ""
    for task in tasks:
        rows += ("<li>%s — %s (%s/%s steps done) "
                 "<form method='post' action='/trigger'>"
                 "<input type='hidden' name='token' value='%s'>"
                 "<input type='hidden' name='job_type' value='%s'>"
                 "<button type='submit'>Run</button></form></li>"
                 % (_esc(task["job_type"]), _esc(task["task"]),
                    task["steps_done"], task["steps_total"],
                    _esc(token), _esc(task["job_type"])))
    if not rows:
        rows = ("<li>No approved, unfinished jobs — approve a plan "
                "first, and remote cannot invent work.</li>")
    last = ""
    for row in log:
        last += ("<li>%s — %s — %s — %s</li>"
                 % (_esc(row.get("time", "")),
                    _esc(row.get("job_type", "")),
                    _esc(row.get("verdict", "")),
                    _esc(row.get("reason", ""))))
    if not last:
        last = "<li>No remote triggers yet.</li>"
    status = ("Listening on %s:%s" % (st["bind"], st["port"])
              if st["listening"]
              else "Not listening — " + st["reason"])
    session = session_line(base=base)
    return ("""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Wren — remote</title></head><body>
<h1>Wren — remote access</h1>
<p>%s</p><p>%s</p>
<h2>Jobs you can run</h2><ul>%s</ul>
<h2>Last triggers</h2><ul>%s</ul>
<form method="post" action="/stop">
<input type="hidden" name="token" value="%s">
<button type="submit">Stop the remote session</button></form>
<form method="post" action="/wake">
<input type="hidden" name="token" value="%s">
<button type="submit">Wake the PC (Wake-on-LAN)</button></form>
<p>The master switch on the PC kills this page entirely.
A lost or stolen phone is the owner's device password's
job — there is no Wren-side revocation.</p>
</body></html>"""
            % (_esc(status), _esc(session), rows, last,
               _esc(token), _esc(token)))


class _RemoteHandler(BaseHTTPRequestHandler):
    """The HTTP handler. It parses the request, hands it to
    the endpoint's pure handle(), and writes the answer. It
    never logs the request line (which can carry the token
    in the query string) — the endpoint's own log records the
    verdict, the source, and the job type, never the token."""

    endpoint = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _dispatch(self, method):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        body = self.rfile.read(length) if length > 0 else b""
        token = self.headers.get("X-Remote-Token") or ""
        code, ctype, payload = self.endpoint.handle(
            source_ip=self.client_address[0], method=method,
            path=self.path, body=body, header_token=token)
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except Exception:
            pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


class RemoteEndpoint:
    """The tiny local endpoint. Binds the tailnet address (or
    loopback) only — never 0.0.0.0, never a public address.
    Token-auth on every request. Every trigger logged (never
    the token). The master switch kills the listener, verified
    by a refused connection after the kill.

    The listener is started explicitly (remote start, or the
    GUI when the program starts and the gates hold) and never
    restarted by a tick — the GUI tick enforces the kill,
    never re-starts it, so a hand-stop stays stopped. An
    explicit bind/port (tests, local-only use) wins over the
    config; otherwise the config drives it."""

    def __init__(self, base=None, bind=None, port=None,
                 switches=None):
        self.base = base
        cfg = load_config(base)
        self.bind = bind or cfg.get("tailnet_ip") or ""
        if port is not None:
            self.port = int(port)
        else:
            self.port = int(cfg.get("port", DEFAULT_PORT))
        self._explicit = bind is not None or port is not None
        self._server = None
        self._thread = None
        self._switches = switches

    def _token_for_page(self):
        return _read_token(self.base) or ""

    def listening(self):
        """True when the socket is open. Never raises."""
        return self._server is not None

    def status(self):
        """Plain facts about the listener. Never raises."""
        cfg = load_config(self.base)
        listening = self._server is not None
        if listening:
            return {"listening": True, "bind": self.bind,
                    "port": self.port,
                    "reason": "Listening on %s:%s."
                              % (self.bind, self.port),
                    "config": config_status(self.base)}
        if not cfg.get("tailnet_ip") and not self.bind:
            reason = ("No tailnet address configured — name the PC's "
                      "Tailscale address first: remote config "
                      "<tailnet-ip>.")
        elif not token_status(self.base).get("has_token"):
            reason = ("No token yet — generate one first: remote token "
                      "new. The endpoint refuses every request without "
                      "a token.")
        else:
            reason = "The endpoint is not running."
        return {"listening": False, "bind": self.bind,
                "port": self.port, "reason": reason,
                "config": config_status(self.base)}

    def _effective_bind(self):
        if self.bind:
            return self.bind
        return load_config(self.base).get("tailnet_ip") or ""

    def _gates_fail(self, switches=None):
        switches = _load_switches(
            switches if switches is not None else self._switches)
        blocked = _gates(switches)
        if blocked:
            return blocked
        if not token_status(self.base).get("has_token"):
            return ("No token yet — generate one first: remote token "
                    "new. The endpoint refuses every request without "
                    "a token.")
        bind = self._effective_bind()
        if not bind:
            return ("No tailnet address configured — name the PC's "
                    "Tailscale address first: remote config "
                    "<tailnet-ip>.")
        if not is_allowed_bind(bind):
            return ("%s is not a Tailscale address — the endpoint "
                    "never binds a public address or 0.0.0.0."
                    % bind)
        return None

    def start(self, switches=None):
        """Start the listener. Returns {"ok", "reason"}.
        Refuses when the switches, the token, or the config
        are not ready — and says which. Never raises."""
        if self._server is not None:
            return {"ok": True,
                    "reason": "Already listening on %s:%s."
                              % (self.bind, self.port)}
        fail = self._gates_fail(switches)
        if fail:
            return {"ok": False, "reason": fail}
        if not self._explicit:
            cfg = load_config(self.base)
            self.bind = cfg.get("tailnet_ip")
            self.port = int(cfg.get("port", DEFAULT_PORT))
        handler = type("RemoteHandler", (_RemoteHandler,),
                       {"endpoint": self})
        try:
            self._server = ThreadingHTTPServer(
                (self.bind, self.port), handler)
        except OSError as e:
            return {"ok": False,
                    "reason": ("Could not listen on %s:%s (%s) — is "
                               "the Tailscale address right, and is "
                               "the mesh up?" % (self.bind, self.port,
                                                e.strerror or e))}
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True,
            kwargs={"poll_interval": 0.2})
        self._thread.start()
        return {"ok": True,
                "reason": "Listening on %s:%s (tailnet only, "
                          "token-authenticated)."
                          % (self.bind, self.port)}

    def stop(self):
        """Stop the listener and end the session. The kill is
        real: the socket closes, and a new connection is
        refused. Returns {"ok", "reason"}. Never raises."""
        was = self._server is not None
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread is not None:
            try:
                self._thread.join(timeout=2)
            except Exception:
                pass
            self._thread = None
        stop_session(self.base)
        if was:
            return {"ok": True,
                    "reason": "The endpoint is stopped — the listener "
                              "is closed and the session is ended."}
        return {"ok": True,
                "reason": "The endpoint was not running; the session "
                          "is ended."}

    def ensure_listener(self, switches=None):
        """Enforce the kill, never re-start. A stop request, a
        failed gate stops a running listener
        and clears the request. When the gates hold and it is
        stopped, it stays stopped until the owner starts it
        by hand (remote start) — a tick never re-opens a door
        the owner closed."""
        if self._server is None:
            return
        if stop_requested(self.base):
            self.stop()
            clear_stop_request(self.base)
            return
        if self._gates_fail(switches):
            self.stop()

    def _deferred_stop(self):
        """Stop the listener a breath after the page's Stop
        reply goes out, so the owner gets her answer first.
        Runs on its own thread; the kill is the same stop()
        as everywhere else."""
        time.sleep(0.3)
        self.stop()
        clear_stop_request(self.base)

    def handle(self, source_ip, method, path, body=b"",
               header_token=""):
        """The request logic, pure and testable: no sockets
        here, just a verdict. Returns (code, content-type,
        body-bytes). Every route needs a valid token; every
        request from outside the mesh is refused. Never
        raises, and never logs a token value."""
        try:
            parsed = urlparse(path or "/")
            query = parse_qs(parsed.query)
            fields = {}
            if (body or b"").strip():
                try:
                    fields = parse_qs(
                        body.decode("utf-8", "replace"))
                except Exception:
                    fields = {}
            if isinstance(header_token, str) and header_token:
                token = header_token
            else:
                vals = query.get("token") or fields.get("token") or []
                token = vals[0] if vals else ""
            route = parsed.path.rstrip("/") or "/"
            if not is_tailnet_ip(source_ip) \
                    and not is_loopback_ip(source_ip):
                log_trigger({"source": source_ip, "job_type": "",
                            "verdict": "refused",
                            "reason": ("Refused: %s is not a Tailscale "
                                      "address and not loopback — the "
                                      "endpoint never serves the public "
                                      "internet." % source_ip)},
                            base=self.base)
                return (403, "text/plain; charset=utf-8",
                        b"Refused: not a Tailscale address. The "
                        b"endpoint never serves the public internet.\n")
            if not check_token(token, base=self.base):
                log_trigger({"source": source_ip, "job_type": "",
                            "verdict": "refused",
                            "reason": "Refused: bad or missing token."},
                            base=self.base)
                return (401, "text/plain; charset=utf-8",
                        b"Refused: bad or missing token. Rotate it if "
                        b"it leaked.\n")
            if method == "GET" and route == "/":
                page = render_page(self, base=self.base)
                return (200, "text/html; charset=utf-8",
                        page.encode("utf-8"))
            if method == "GET" and route == "/status":
                return (200, "application/json",
                        json.dumps(self.status(),
                                   indent=2).encode("utf-8"))
            if method == "POST" and route == "/trigger":
                vals = fields.get("job_type") or []
                job_type = (vals[0] if vals else "").strip()
                res = trigger_job(job_type, source="remote-page",
                                  switches=self._switches,
                                  base=self.base)
                if res.get("ran"):
                    body = ("Ran '%s'. %s\n"
                            % (job_type, res.get("reason", "")))
                    return (200, "text/plain; charset=utf-8",
                            body.encode("utf-8"))
                return (200, "text/plain; charset=utf-8",
                        ("Did not run. %s\n"
                         % res.get("reason", "")).encode("utf-8"))
            if method == "POST" and route == "/stop":
                res = request_stop(self.base, source="remote-page")
                threading.Thread(target=self._deferred_stop,
                                 daemon=True).start()
                if res.get("session_was_active"):
                    body = ("The remote session is ended."
                            if not res.get("job_was_running")
                            else "The remote session is ended; the "
                                 "running job stops between steps.")
                else:
                    body = "No remote session was active."
                return (200, "text/plain; charset=utf-8",
                        (body + "\n").encode("utf-8"))
            if method == "POST" and route == "/wake":
                res = wake_pc(base=self.base)
                code = 200 if res.get("ok") else 400
                return (code, "text/plain; charset=utf-8",
                        (res.get("reason", "") + "\n").encode("utf-8"))
            return (404, "text/plain; charset=utf-8",
                    b"Not found.\n")
        except Exception as e:
            return (500, "text/plain; charset=utf-8",
                    ("Something went wrong (%s). Nothing ran.\n"
                     % e.__class__.__name__).encode("utf-8"))


# --- Status, for the CLI ----------------------------------------------


def status_summary(base=None, endpoint=None):
    """Plain words about the whole remote state: switches,
    config, token, listener, session. Never raises."""
    try:
        from tools import steps_engine as _se
        switches = _se.load_switches()
    except Exception:
        switches = {}
    lines = []
    if switches.get("remote_access"):
        lines.append("Remote access switch: ON.")
    else:
        lines.append("Remote access switch: OFF — nothing remote runs "
                     "until it is on.")
    if switches.get("master", True):
        lines.append("Master switch: ON.")
    else:
        lines.append("Master switch: OFF — nothing runs.")
    if switches.get("automation"):
        lines.append("Automation switch: ON.")
    else:
        lines.append("Automation switch: OFF — jobs never run.")
    lines.append(config_status(base))
    tok = token_status(base)
    if tok.get("has_token"):
        made = tok.get("rotated") or tok.get("created")
        lines.append("Token: set%s. (The value is never shown.)"
                     % (" (rotated %s)" % made if made else ""))
    else:
        lines.append("Token: not set — remote token new, then put the "
                     "value on the phone.")
    if endpoint is not None:
        lines.append(endpoint.status().get("reason", ""))
    lines.append(session_line(base))
    tasks = list_remote_tasks(base=base)
    if tasks:
        lines.append("Jobs you can run remotely:")
        for task in tasks:
            lines.append("  - %s — %s (%s/%s steps done)"
                         % (task["job_type"], task["task"],
                            task["steps_done"], task["steps_total"]))
    else:
        lines.append("No approved, unfinished jobs — remote cannot "
                     "invent work.")
    return "\n".join(lines)
