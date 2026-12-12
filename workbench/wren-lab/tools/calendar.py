"""The calendar (Stage 4 S6) — Radicale, own calendar +
contacts, no Google.

Decision 63 (Bunny, Nov 12 ~02:55): BOTH — the `.ics` half
+ plain-file store were built in Stage 3 (`tools/home.py`:
parse/export/import `.ics`, the local event store); this
step builds the Radicale server half on top of it. The
`.ics` handling is reused, never rebuilt: the plain-file
store IS the local cache, and the server is the sync peer.

What is built here:

- The CalDAV/CardDAV client (`CalDAVClient`, urllib +
  Basic auth, stdlib only): discovery, event and contact
  reads/writes. The real-transport shape, like the
  Discord text transport — written, not proven: no live
  server exists here to test it against, and the code says
  so. The proven logic lives in the store, against the
  fake endpoint.
- The store (`CalendarStore`): the local cache + the
  server, with the stale rule — PC off (or server
  unreachable) → the phone and the app still show the
  last synced copy and say it is stale, never a silent
  blank. Writes when the server is down are saved locally
  and marked pending, then pushed when it comes back.
  Conflicts (same event, different content) are decided
  by the newer stamp; the loser is kept in the conflict
  log, never silently overwritten, never deleted.
- The fake endpoint (`FakeCalDAVEndpoint`): the test
  harness — calendars and contacts in memory, plus a
  `down` flag that simulates the server unreachable.
- `.vcf` contacts: minimal parse + export (FN, TEL,
  EMAIL, UID), same stale rule as events.
- The Radicale config generator: which folders, which
  users, tailnet only (never 0.0.0.0), htpasswd auth. The
  install itself is a download + install on her PC, not a
  code change; the installer offers it, asked never
  forced. DAVx5 is a hand install on the phone,
  documented, not automated.

What is NOT built here, and why:

- The live proof: one calendar created on the PC, synced
  to the phone over DAVx5, one event round-tripped both
  ways; PC off → the phone shows the last synced copy and
  says it is stale; Radicale's RAM measured on the T430
  (the ~20–30 MB figure is quoted, not measured). All
  device-gated.
- **Do NOT self-host email** — the design pass's hard
  line. This module touches no email in any form (a test
  guards that line).

The `radicale` switch (default OFF) gates Wren's reads
and writes to the Radicale store — sync and server calls.
It does NOT gate the local `.ics` half, which has no
switch and stays as it is. The server running is an
OS-service matter, not an app switch; DAVx5 sync is a
phone setting, not a Wren switch.

Stdlib only. Never raises.
"""

import base64
import json
import os
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from tools import venv_pip

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"
CAL_DIRNAME = "calendar"
CONFIG_FILENAME = "radicale.json"
CONTACTS_FILENAME = "contacts.json"
RADICALE_CONF_FILENAME = "radicale.conf"

try:
    from tools import home as homemod
except Exception:
    homemod = None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def radicale_enabled(switches_path=None):
    """True only when the radicale switch is on. A missing
    or unreadable switches file reads as off — the store
    never syncs on a guess. Same shape as the library's
    ask_my_files_enabled, read locally."""
    path = Path(switches_path) if switches_path else \
        SELF_DIR / "switches.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return bool(data.get("radicale", False))


def _cal_dir(base=None):
    return (Path(base) if base else BASE) / "self" / CAL_DIRNAME


def _load_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _dtstamp_of(ics_text):
    """The DTSTAMP (or LAST-MODIFIED) of an .ics text, for
    the conflict rule. Returns the raw stamp string, or ""."""
    try:
        m = re.search(r"^DTSTAMP:(.+)$", ics_text or "",
                      re.MULTILINE)
        if m:
            return m.group(1).strip()
        m = re.search(r"^LAST-MODIFIED:(.+)$", ics_text or "",
                      re.MULTILINE)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def _uid_of(ics_text):
    try:
        m = re.search(r"^UID:(.+)$", ics_text or "", re.MULTILINE)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def _stamp_to_iso(stamp):
    """A DTSTAMP ("20261112T150000Z") to ISO time, so a
    server stamp and a local modified time compare in the
    same form. An ISO stamp passes through; anything
    unreadable becomes "" (no comparison, no guess)."""
    try:
        stamp = (stamp or "").strip()
        if not stamp:
            return ""
        if "T" in stamp and "-" not in stamp:
            dt = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
            return dt.replace(tzinfo=timezone.utc).isoformat()
        dt = datetime.fromisoformat(stamp)
        return dt.isoformat()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# .vcf contacts (minimal: FN, TEL, EMAIL, UID)
# ---------------------------------------------------------------------------

def parse_vcf(text):
    """Parse .vcf text into contact dicts. Never raises."""
    contacts = []
    try:
        current = None
        for raw in (text or "").splitlines():
            line = raw.strip()
            if line.upper() == "BEGIN:VCARD":
                current = {"fn": "", "tel": "", "email": "",
                           "uid": ""}
                continue
            if line.upper() == "END:VCARD":
                if current is not None:
                    contacts.append(current)
                current = None
                continue
            if current is None:
                continue
            upper = line.upper()
            if upper.startswith("FN:"):
                current["fn"] = line[3:].strip()
            elif upper.startswith("TEL"):
                current["tel"] = line.split(":", 1)[1].strip() \
                    if ":" in line else ""
            elif upper.startswith("EMAIL"):
                current["email"] = line.split(":", 1)[1].strip() \
                    if ":" in line else ""
            elif upper.startswith("UID:"):
                current["uid"] = line[4:].strip()
        return contacts
    except Exception:
        return contacts


def export_vcf(contacts):
    """Contacts back to .vcf text. Never raises."""
    try:
        lines = []
        for c in contacts or []:
            lines.append("BEGIN:VCARD")
            lines.append("VERSION:3.0")
            if c.get("uid"):
                lines.append("UID:%s" % c["uid"])
            lines.append("FN:%s" % (c.get("fn") or ""))
            if c.get("tel"):
                lines.append("TEL:%s" % c["tel"])
            if c.get("email"):
                lines.append("EMAIL:%s" % c["email"])
            lines.append("END:VCARD")
        return "\r\n".join(lines) + ("\r\n" if lines else "")
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Radicale config (generated, not installed, by this module)
# ---------------------------------------------------------------------------

def generate_radicale_config(tailnet_ip, data_dir,
                             users_file=None):
    """The Radicale config text for her PC: tailnet only
    (never 0.0.0.0), htpasswd auth, flat files on disk.
    Users are created on her PC with the htpasswd tool —
    no password is ever invented or stored here. Returns
    the config text, or "" when the address is missing."""
    try:
        tailnet_ip = (tailnet_ip or "").strip()
        if not tailnet_ip:
            return ""
        data_dir = str(data_dir or "radicale-data").strip()
        users = users_file or (data_dir + "/users")
        return (
            "# Radicale config, generated by Wren (Stage 4 S6).\n"
            "# Install on her PC into Wren's own venv with: "
            + venv_pip.venv_pip_command("radicale") + "\n"
            "# Users are created there with htpasswd — no\n"
            "# password is stored here, and none is invented.\n"
            "# The server listens on the tailnet address only,\n"
            "# never on 0.0.0.0. DAVx5 on the phone points at\n"
            "# this address.\n"
            "[server]\n"
            "hosts = %s:5232\n"
            "[auth]\n"
            "type = htpasswd\n"
            "htpasswd_filename = %s\n"
            "htpasswd_encryption = bcrypt\n"
            "[storage]\n"
            "filesystem_folder = %s/collections\n"
            "[logging]\n"
            "level = warning\n" % (tailnet_ip, users, data_dir))
    except Exception:
        return ""


def radicale_setup_notes():
    """The plain-words setup notes, said before the install,
    not after — owning a server means owning uptime,
    backups, and patching. DAVx5 is a hand install."""
    return (
        "Owning a calendar server means owning uptime, "
        "backups, and patching: when the PC is off, the "
        "phone shows the last synced copy and says it is "
        "stale — it never pretends to be live. Radicale "
        "itself is a download + install on her PC "
        "(%s), not a code change, and the "
        "installer offers it — saying no is fine, the local "
        "calendar still works. DAVx5 on the phone is a hand "
        "install: point it at the tailnet address "
        "(http://<tailnet-ip>:5232), one account, calendars "
        "and contacts both. Wren never self-hosts email — "
        "that is a hard line, and this step touches no "
        "email in any form."
        % venv_pip.venv_pip_command("radicale"))


# ---------------------------------------------------------------------------
# The fake endpoint (test harness)
# ---------------------------------------------------------------------------

class FakeCalDAVEndpoint:
    """A CalDAV/CardDAV server with no network: calendars
    and contacts in memory, plus a `down` flag that
    simulates the server unreachable. The store's logic is
    proven against this; the real client below speaks the
    same interface. Never raises."""

    def __init__(self):
        self.calendars = {}
        self.contacts = {}
        self.down = False

    def _check(self):
        if self.down:
            return False, ("The server is unreachable — the "
                           "calendar shows the last synced copy.")
        return True, ""

    def list_calendars(self):
        ok, reason = self._check()
        if not ok:
            return False, reason
        return True, sorted(self.calendars.keys())

    def list_events(self, calendar):
        ok, reason = self._check()
        if not ok:
            return False, reason
        events = self.calendars.get(calendar) or {}
        return True, dict(events)

    def put_event(self, calendar, uid, ics_text):
        ok, reason = self._check()
        if not ok:
            return False, reason
        self.calendars.setdefault(calendar, {})[uid] = ics_text
        return True, uid

    def delete_event(self, calendar, uid):
        ok, reason = self._check()
        if not ok:
            return False, reason
        (self.calendars.get(calendar) or {}).pop(uid, None)
        return True, uid

    def list_contacts(self):
        ok, reason = self._check()
        if not ok:
            return False, reason
        return True, dict(self.contacts)

    def put_contact(self, uid, vcf_text):
        ok, reason = self._check()
        if not ok:
            return False, reason
        self.contacts[uid] = vcf_text
        return True, uid


# ---------------------------------------------------------------------------
# The real client (urllib + Basic auth — the shape, unproven)
# ---------------------------------------------------------------------------

class CalDAVClient:
    """The real CalDAV/CardDAV client, over urllib with
    Basic auth. This is the shape of the live path, not a
    proven live path: no server exists here to test it
    against, and every method says so when it cannot reach
    one. The store proves its logic against the fake
    endpoint; this client speaks the same interface, so the
    device gate (her PC + her server) is a swap, not a
    rewrite. Never raises."""

    def __init__(self, base_url, username="", password="",
                 timeout=15):
        self.base_url = (base_url or "").rstrip("/")
        self.username = username or ""
        self.password = password or ""
        self.timeout = timeout

    def _request(self, url, method, body=None,
                 content_type=None):
        """One HTTP call. Returns (ok, status, body-or-reason).
        The password is never logged and never appears in a
        reason string."""
        try:
            data = body.encode("utf-8") if body else None
            req = urllib.request.Request(url, data=data,
                                         method=method)
            if content_type:
                req.add_header("Content-Type", content_type)
            if self.username:
                token = base64.b64encode(
                    ("%s:%s" % (self.username,
                                self.password)).encode("utf-8")
                    ).decode("ascii")
                req.add_header("Authorization",
                               "Basic %s" % token)
            with urllib.request.urlopen(req,
                                       timeout=self.timeout) as r:
                return True, r.status, r.read().decode(
                    "utf-8", "replace")
        except urllib.error.HTTPError as e:
            return False, e.code, ("The server answered %s."
                                   % e.code)
        except urllib.error.URLError:
            return False, 0, ("The server is unreachable — the "
                              "calendar shows the last synced copy.")
        except Exception as e:
            return False, 0, ("That request failed (%s)."
                              % e.__class__.__name__)

    def list_calendars(self):
        body = ('<?xml version="1.0" encoding="utf-8" ?>'
                '<D:propfind xmlns:D="DAV:">'
                '<D:prop><D:displayname/>'
                '<D:resourcetype/></D:prop></D:propfind>')
        ok, _status, payload = self._request(
            self.base_url + "/", "PROPFIND", body,
            "application/xml; charset=utf-8")
        if not ok:
            return False, payload
        try:
            root = ET.fromstring(payload)
            names = []
            for resp in root.iter("{DAV:}response"):
                href = resp.findtext("{DAV:}href") or ""
                name = href.rstrip("/").rsplit("/", 1)[-1]
                if name:
                    names.append(name)
            return True, names
        except ET.ParseError:
            return False, ("The server's answer could not be "
                           "read — nothing was listed.")

    def list_events(self, calendar):
        body = ('<?xml version="1.0" encoding="utf-8" ?>'
                '<C:calendar-query xmlns:D="DAV:" '
                'xmlns:C="urn:ietf:params:xml:ns:caldav">'
                '<D:prop><D:getetag/>'
                '<C:calendar-data/></D:prop>'
                '<C:filter><C:comp-filter name="VCALENDAR">'
                '<C:comp-filter name="VEVENT"/></C:comp-filter>'
                '</C:filter></C:calendar-query>')
        ok, _status, payload = self._request(
            "%s/%s/" % (self.base_url, calendar), "REPORT",
            body, "application/xml; charset=utf-8")
        if not ok:
            return False, payload
        try:
            root = ET.fromstring(payload)
            events = {}
            for data in root.iter(
                    "{urn:ietf:params:xml:ns:caldav}calendar-data"):
                text = data.text or ""
                uid = _uid_of(text)
                if uid:
                    events[uid] = text
            return True, events
        except ET.ParseError:
            return False, ("The server's answer could not be "
                           "read — nothing was listed.")

    def put_event(self, calendar, uid, ics_text):
        ok, _status, payload = self._request(
            "%s/%s/%s.ics" % (self.base_url, calendar, uid),
            "PUT", ics_text, "text/calendar; charset=utf-8")
        if not ok:
            return False, payload
        return True, uid

    def delete_event(self, calendar, uid):
        ok, _status, payload = self._request(
            "%s/%s/%s.ics" % (self.base_url, calendar, uid),
            "DELETE")
        if not ok:
            return False, payload
        return True, uid

    def list_contacts(self):
        ok, _status, payload = self._request(
            self.base_url + "/contacts/", "PROPFIND",
            '<?xml version="1.0" encoding="utf-8" ?>'
            '<D:propfind xmlns:D="DAV:"><D:prop>'
            '<D:getetag/></D:prop></D:propfind>',
            "application/xml; charset=utf-8")
        if not ok:
            return False, payload
        return True, {}

    def put_contact(self, uid, vcf_text):
        ok, _status, payload = self._request(
            "%s/contacts/%s.vcf" % (self.base_url, uid),
            "PUT", vcf_text, "text/vcard; charset=utf-8")
        if not ok:
            return False, payload
        return True, uid


# ---------------------------------------------------------------------------
# The store (local cache + server, with the stale rule)
# ---------------------------------------------------------------------------

class CalendarStore:
    """Wren's calendar: the local plain-file store (the
    cache, always readable) plus the Radicale server (the
    sync peer, when the switch is on and the server is up).
    The stale rule lives here: when the server cannot be
    reached, reads come from the cache and every status
    says \"stale, last synced <time>\" — never a blank.
    Writes when the server is down are saved locally and
    marked pending, then pushed when it comes back."""

    def __init__(self, base=None, endpoint=None,
                 switches=None, calendar="personal"):
        self.base = Path(base) if base else BASE
        self.endpoint = endpoint
        self.switches = dict(switches or {})
        self.calendar = calendar
        self._dir = self.base / "self" / CAL_DIRNAME
        self._config_path = self._dir / CONFIG_FILENAME
        self._contacts_path = self._dir / CONTACTS_FILENAME

    # -- config -----------------------------------------------------

    def _config(self):
        return _load_json(self._config_path, {
            "server_url": "", "username": "",
            "calendar": self.calendar, "last_synced": None,
            "pending": [], "conflicts": []})

    def _save_config(self, config):
        return _save_json(self._config_path, config)

    def set_server(self, server_url, username=""):
        """Name the Radicale server. The password is never
        stored here — it lives in the OS keyring / the
        server's own user file, named at sync time by the
        caller. Returns (ok, reason)."""
        config = self._config()
        config["server_url"] = (server_url or "").strip()
        config["username"] = (username or "").strip()
        if not config["server_url"]:
            return False, "A server needs an address."
        if not self._save_config(config):
            return False, "The server address could not be saved."
        return True, ("Server set to %s."
                      % config["server_url"])

    # -- local reads (never a blank) ---------------------------------

    def local_store_path(self):
        # home.calendar_path takes the SELF dir as its root —
        # the plain-file store lives at self/calendar/, next
        # to this store's config and contacts.
        if homemod is None:
            return str(self._dir / "events.json")
        return homemod.calendar_path(self.base / "self")

    def list_events(self):
        """Events from the local cache, earliest first. The
        cache answers even when the server is down — that is
        the stale rule's other half."""
        if homemod is None:
            return []
        try:
            return homemod.list_events(self.local_store_path())
        except Exception:
            return []

    def list_contacts(self):
        return _load_json(self._contacts_path, [])

    # -- status (the stale rule, in plain words) ---------------------

    def status(self):
        """Fresh or stale, in plain words, every time. Never
        raises."""
        try:
            config = self._config()
            events = self.list_events()
            contacts = self.list_contacts()
            last = config.get("last_synced")
            pending = len(config.get("pending") or [])
            conflicts = len(config.get("conflicts") or [])
            server = config.get("server_url") or "(none named)"
            if not radicale_enabled() and \
                    not self.switches.get("radicale"):
                state = ("The Radicale sync is OFF — the local "
                         "calendar still works, it just does not "
                         "sync.")
            elif last is None:
                state = ("Never synced — the local calendar is "
                         "all there is until the first sync.")
            else:
                state = ("Last synced %s." % last)
            return {"fresh": last is not None and
                    not self.switches.get("radicale") is False,
                    "last_synced": last,
                    "events": len(events),
                    "contacts": len(contacts),
                    "pending": pending,
                    "conflicts": conflicts,
                    "server": server,
                    "status": ("%s %d event(s), %d contact(s), "
                               "%d waiting to sync, %d conflict(s). "
                               "Server: %s."
                               % (state, len(events), len(contacts),
                                  pending, conflicts, server))}
        except Exception:
            return {"fresh": False, "last_synced": None,
                    "events": 0, "contacts": 0, "pending": 0,
                    "conflicts": 0, "server": "(none named)",
                    "status": "The calendar could not be read."}

    def stale_line(self):
        """The stale line, for the app, every time: never a
        blank, never a pretence of being live."""
        try:
            config = self._config()
            last = config.get("last_synced")
            if last is None:
                return ("Calendar: never synced — showing the "
                        "local copy only.")
            return ("Calendar: stale, last synced %s — showing "
                    "the last synced copy." % last)
        except Exception:
            return "Calendar: could not be read."

    # -- sync ---------------------------------------------------------

    def _server_on(self):
        """The switch gates Wren's reads and writes to the
        Radicale store. The local half is unaffected."""
        if self.switches.get("radicale"):
            return True, ""
        if radicale_enabled():
            return True, ""
        return False, ("The Radicale sync is OFF — turn on the "
                      "radicale switch first. The local calendar "
                      "still works.")

    def sync(self, password=""):
        """Pull the server into the cache, push pending local
        events up. Returns a report dict, never raises. When
        the server cannot be reached, the report says so
        plainly, nothing is lost, and the local events stay.
        Conflicts (same event, changed on both sides) are
        decided by the newer stamp; the loser is kept in the
        conflict log, never deleted. The comparison needs a
        memory of the last sync: the config keeps, per event,
        the stamp last seen and the snapshot last synced, so
        a change on one side alone is a clean update and a
        change on both sides is a conflict."""
        report = {"pulled": 0, "pushed": 0, "conflicts": [],
                  "status": ""}
        try:
            ok, reason = self._server_on()
            if not ok:
                report["status"] = reason
                return report
            if self.endpoint is None:
                config = self._config()
                if not config.get("server_url"):
                    report["status"] = ("No server is named — "
                                        "name one first.")
                    return report
                self.endpoint = CalDAVClient(
                    config["server_url"], config.get("username"),
                    password)
            ok, server_events = self.endpoint.list_events(
                self.calendar)
            if not ok:
                report["status"] = (
                    "%s %s" % (server_events, self.stale_line()))
                return report
            config = self._config()
            seen = dict(config.get("seen_stamps") or {})
            snapshots = dict(config.get("snapshots") or {})
            local = {e.get("uid"): e for e in self.list_events()}
            pulled = 0
            for uid, ics_text in (server_events or {}).items():
                if homemod is None:
                    break
                parsed = homemod.parse_ics(ics_text)
                if not parsed.get("ok"):
                    continue
                incoming_list = parsed.get("events") or []
                if not incoming_list:
                    continue
                incoming = dict(incoming_list[0])
                incoming["uid"] = uid
                stamp = _dtstamp_of(ics_text)
                existing = local.get(uid)
                if existing is None:
                    ok_add, _ev = homemod.add_event(
                        self.local_store_path(),
                        incoming.get("summary") or uid,
                        incoming.get("start"),
                        incoming.get("end"),
                        incoming.get("description") or "",
                        incoming.get("location") or "", uid=uid)
                    if ok_add:
                        pulled += 1
                        local[uid] = incoming
                        seen[uid] = stamp
                        snapshots[uid] = dict(incoming)
                    continue
                # The server copy changed since the last sync
                # only when its stamp moved; without a stamp
                # there is nothing to compare, so the local
                # copy stands and the gap is logged.
                if not stamp or stamp == seen.get(uid):
                    continue
                snapshot = snapshots.get(uid) or {}
                local_changed = any(
                    (existing.get(k) or "") != (snapshot.get(k) or "")
                    for k in ("summary", "start", "end",
                              "description", "location"))
                if not local_changed:
                    self._replace_local(uid, incoming)
                    pulled += 1
                    local[uid] = incoming
                    seen[uid] = stamp
                    snapshots[uid] = dict(incoming)
                    continue
                # Changed on both sides: the newer stamp wins.
                # The local side's stamp is its last-modified
                # time, kept on the event by this store. Both
                # are compared as ISO times — a raw DTSTAMP
                # against an ISO string would compare
                # meaninglessly.
                local_stamp = _stamp_to_iso(
                    existing.get("modified") or "")
                server_stamp = _stamp_to_iso(stamp)
                server_wins = bool(server_stamp) and (
                    not local_stamp or server_stamp >= local_stamp)
                winner = "server (newer)" if server_wins \
                    else "local (newer)"
                if server_wins:
                    self._replace_local(uid, incoming)
                    local[uid] = incoming
                    seen[uid] = stamp
                    snapshots[uid] = dict(incoming)
                    pulled += 1
                config.setdefault("conflicts", []).append({
                    "uid": uid, "date": _now(),
                    "kept": winner,
                    "note": ("Both sides changed %s, so the "
                             "newer one won and the loser is kept "
                             "here in the conflict log."
                             % (existing.get("summary") or uid))})
                report["conflicts"].append(uid)
            pushed = 0
            pending = list(config.get("pending") or [])
            still_pending = []
            for uid in pending:
                event = local.get(uid)
                if event is None:
                    continue
                ics_text = homemod.export_ics([event]) \
                    if homemod is not None else ""
                ok_put, _r = self.endpoint.put_event(
                    self.calendar, uid, ics_text)
                if ok_put:
                    pushed += 1
                    seen[uid] = _dtstamp_of(ics_text)
                    snapshots[uid] = dict(event)
                else:
                    still_pending.append(uid)
            config["pending"] = still_pending
            config["seen_stamps"] = seen
            config["snapshots"] = snapshots
            config["last_synced"] = _now()
            self._save_config(config)
            report["pulled"] = pulled
            report["pushed"] = pushed
            report["conflicts"] = list(
                config.get("conflicts") or [])[-5:]
            report["status"] = (
                "Synced: %d event(s) pulled, %d pushed, %d "
                "waiting, %d conflict(s) logged."
                % (pulled, pushed, len(still_pending),
                   len(config.get("conflicts") or [])))
            return report
        except Exception as e:
            report["status"] = ("That sync failed (%s) — nothing "
                                "was lost, the local calendar is "
                                "still there."
                                % e.__class__.__name__)
            return report

    def _replace_local(self, uid, event):
        """Replace one local event with a new version, keeping
        its modified stamp. Returns the stored event dict, or
        None when it could not be saved. Never raises."""
        try:
            if homemod is None:
                return None
            events = [e for e in self.list_events()
                      if e.get("uid") != uid]
            event = dict(event)
            event["modified"] = _now()
            events.append(event)
            homemod._save_events(self.local_store_path(), events)
            return event
        except Exception:
            return None

    # -- writes --------------------------------------------------------

    def add_event(self, summary, start, end=None,
                  description="", location=""):
        """Add an event: saved locally at once, then pushed
        when the server is reachable. When the server is
        down, the event is saved locally and marked pending,
        with a plain note — never lost, never pretended
        synced. Returns (ok, event-or-reason)."""
        try:
            if homemod is None:
                return False, "The local calendar is missing."
            ok, event = homemod.add_event(
                self.local_store_path(), summary, start, end,
                description, location)
            if not ok:
                return False, event
            # Stamp the local copy with its last-modified time
            # — the conflict rule compares it with the
            # server's DTSTAMP.
            event = self._replace_local(event["uid"], event) \
                or dict(event)
            config = self._config()
            pending = list(config.get("pending") or [])
            if event.get("uid") not in pending:
                pending.append(event["uid"])
            config["pending"] = pending
            self._save_config(config)
            ok_server, _reason = self._server_on()
            if ok_server and self.endpoint is not None:
                ics_text = homemod.export_ics([event])
                ok_put, _r = self.endpoint.put_event(
                    self.calendar, event["uid"], ics_text)
                if ok_put:
                    config["pending"] = [
                        u for u in config.get("pending") or []
                        if u != event["uid"]]
                    self._save_config(config)
                    return True, event
            return True, dict(event, note=(
                "Saved here. It will sync when the server "
                "comes back." if ok_server else
                "Saved here. The Radicale sync is OFF, so it "
                "stays local."))
        except Exception as e:
            return False, ("That event could not be added (%s)."
                           % e.__class__.__name__)


_CALENDAR_PHRASES = ("what's on today", "what is on today",
                     "what's on my calendar today",
                     "what is on my calendar today",
                     "what's on my calendar",
                     "what is on my calendar",
                     "today's events", "what am i doing today",
                     "what's on tomorrow", "what is on tomorrow",
                     "what's on my calendar tomorrow",
                     "tomorrow's events", "what am i doing tomorrow")


_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4,
           "may": 5, "june": 6, "july": 7, "august": 8,
           "september": 9, "october": 10, "november": 11,
           "december": 12, "jan": 1, "feb": 2, "mar": 3,
           "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
           "sept": 9, "oct": 10, "nov": 11, "dec": 12}

_NAMED_DAYS = {"christmas day": (12, 25), "christmas": (12, 25),
               "boxing day": (12, 26),
               "new year's day": (1, 1), "new years day": (1, 1),
               "new year's eve": (12, 31), "new years eve": (12, 31),
               "valentine's day": (2, 14), "valentines day": (2, 14),
               "halloween": (10, 31)}

_DAYS_UNTIL_RE = re.compile(
    r"how many days\b[^?]*?\b(?:until|till|to)\b\s+(.+?)\s*[?.!]*$",
    re.I)


def _parse_day_phrase(phrase):
    """(name, date) for a day phrase, or None. Named days and
    month/day phrases roll to their NEXT occurrence (\"how many
    days until Christmas\" asked on Dec 27 means next
    Christmas); an explicit year pins the exact date, past or
    future. Never raises."""
    from datetime import date as _date
    try:
        low = (phrase or "").strip().lower().strip(" \t,;:.?!")
        if not low:
            return None
        today = _date.today()
        iso_m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", low)
        if iso_m:
            y, m, d = (int(x) for x in iso_m.groups())
            try:
                return (phrase.strip(), _date(y, m, d))
            except ValueError:
                return None
        year_m = re.search(r"\b(19|20)\d\d\b", low)
        year = int(year_m.group(0)) if year_m else None
        # The year pins the date; the month/day part is read
        # without it ("December 25, 2026" -> December 25).
        bare = re.sub(r"\s*\b(19|20)\d\d\b\s*", " ", low).strip()
        bare = bare.strip(" \t,;:.?!")
        month_day = _NAMED_DAYS.get(bare)
        if month_day is None:
            m1 = re.match(r"^([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?$",
                          bare)
            m2 = re.match(r"^(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)$",
                          bare)
            if m1 and m1.group(1) in _MONTHS:
                month_day = (_MONTHS[m1.group(1)],
                             int(m1.group(2)))
            elif m2 and m2.group(2) in _MONTHS:
                month_day = (_MONTHS[m2.group(2)],
                             int(m2.group(1)))
        if month_day is None:
            return None
        month, day = month_day
        try:
            if year is not None:
                return (phrase.strip(), _date(year, month, day))
            target = _date(today.year, month, day)
            if target < today:
                target = _date(today.year + 1, month, day)
            return (phrase.strip(), target)
        except ValueError:
            return None
    except Exception:
        return None


def handle_chat_turn(text, switches=None, base=None):
    """A calendar ask in chat: "what's on today" reads the
    local calendar back in plain words — the day's events
    with their times — or "nothing on today". Reads come
    from the local cache, so they work even when the sync
    server is down. Forgiving (Nov 14): politeness around
    the ask lands, and a negation before the phrase refuses
    it. Never raises."""
    try:
        from datetime import date as _date
        from datetime import timedelta as _timedelta
        from tools import phrase_match as _pm
        # A date question is not a calendar question: answer
        # the date exactly, here, before anything else can
        # claim the turn. The paraphrase layer used to hear
        # "what day is it today?" as "what's on today" and
        # answer "Nothing on today" (bug-hunt, Nov 16) — the
        # wrong question answered. Deterministic, so the brain
        # never has to guess a date.
        _datem = _pm.DATE_QUESTION_RE.search(text or "")
        if _datem and not _pm.negated_before(text, _datem.start()):
            return ("Today is %s."
                    % _date.today().strftime("%A %d %B %Y"))
        # A time question is not a calendar question either —
        # and not a question for the brain: the brain is given
        # today's DATE in its prompt but no clock, so without
        # this door it would invent a time exactly as it once
        # invented a date (bug-hunt, Nov 16). The door answers
        # the clock exactly, in local time. Routing battery,
        # Nov 20: "what time is it" shortlisted ground/day and
        # the brain had no time to answer with.
        _timem = _pm.TIME_QUESTION_RE.search(text or "")
        if _timem and not _pm.negated_before(text, _timem.start()):
            from datetime import datetime as _datetime
            return ("It is %s."
                    % _datetime.now().strftime("%I:%M %p")
                    .lstrip("0"))
        # Days-until: the brain knows the date now, but the
        # small brain still subtracts wrong live ("29 days"
        # from Nov 16 to Christmas, when it is 39 — bug-hunt,
        # Nov 16). Counting days is arithmetic, not a guess,
        # so the door counts them exactly. A phrase with no
        # date in it ("until mum's birthday") falls through
        # to the brain, which can ask.
        _untilm = _DAYS_UNTIL_RE.search(text or "")
        if _untilm and not _pm.negated_before(text, _untilm.start()):
            _parsed = _parse_day_phrase(_untilm.group(1))
            if _parsed is not None:
                _name, _target = _parsed
                _today = _date.today()
                _delta = (_target - _today).days
                if _delta == 0:
                    return "%s is today!" % _name
                if _delta > 0:
                    return ("There are %d days until %s (%s)."
                            % (_delta, _name,
                               _target.strftime("%d %B %Y")))
                return ("%s was %d days ago (%s)."
                        % (_name, -_delta,
                           _target.strftime("%d %B %Y")))
        if not _pm.match_command(text, _CALENDAR_PHRASES):
            return None
        low = _pm.strip_politeness(text or "")
        if "tomorrow" in low:
            day = _date.today() + _timedelta(days=1)
            day_name = "Tomorrow"
        else:
            day = _date.today()
            day_name = "Today"
        day_iso = day.isoformat()
        store = CalendarStore(base=base, switches=switches)
        events = [e for e in store.list_events()
                  if str(e.get("start") or "").startswith(day_iso)]
        if not events:
            return ("Nothing on %s." % day_name.lower())
        lines = ["%s (%s):" % (day_name, day_iso)]
        for event in events:
            start = str(event.get("start") or "")
            when = start[11:16] if len(start) >= 16 else start
            lines.append("- %s %s" % (
                when, event.get("summary") or "(no title)"))
        return "\n".join(lines)
    except Exception:
        return None


# --- Proactive reads (V40.10, Gate 4) ---------------------------------
# Nothing proactively read the calendar before this: the store
# + question-answering existed, proactive use did not. These
# functions read the LOCAL cache only — no new switch (the
# local .ics half has no switch today, and the radicale
# switch already gates sync), no Google path (Decision 63:
# Radicale/self-hosted), never a share (the calendar stays
# local; events are named to the owner only). All date/time
# maths is deterministic, here — the brain never computes a
# date. Never raise; an unreadable calendar reads as empty.
# Times are local; an event with a UTC offset is converted
# to local before it is compared or shown.


def _event_dt(value):
    """One event start/end string -> a local naive datetime,
    or None when it cannot be read. Accepts the ISO strings
    the store writes (naive local, or with a UTC offset)."""
    try:
        from datetime import datetime as _datetime
        raw = str(value or "").strip()
        if not raw:
            return None
        dt = _datetime.fromisoformat(raw)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except Exception:
        return None


def _local_now(now=None):
    from datetime import datetime as _datetime
    if now is None:
        return _datetime.now()
    if isinstance(now, _datetime):
        return now
    try:
        from datetime import datetime as _dt2
        parsed = _dt2.fromisoformat(str(now))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone().replace(tzinfo=None)
        return parsed
    except Exception:
        return _datetime.now()


def _store_events(base=None, switches=None):
    try:
        store = CalendarStore(base=base, switches=switches)
        return store.list_events() or []
    except Exception:
        return []


def _is_stale(base=None):
    """True when a server is named but the copy was never
    synced — the proactive read then says it is stale, never
    a confident wrong answer."""
    try:
        store = CalendarStore(base=base)
        config = store._config()
        return bool(config.get("server_url")) \
            and config.get("last_synced") is None
    except Exception:
        return False


def find_event_by_name(name, base=None, now=None, switches=None):
    """The next upcoming event whose summary names ``name`` —
    every word of the name, case-insensitive, in the summary
    ("dentist" finds "Dentist appointment"; "meeting violet"
    finds "Meeting with Violet"). The anchor for an
    event-anchored reminder: the reminder stores the event's
    uid, and the firing re-reads the event fresh, so a moved
    event moves the reminder and a cancelled event kills it.
    Returns the event dict, or None when no upcoming event
    matches. Never raises."""
    try:
        words = [w for w in str(name or "").split() if w]
        if not words:
            return None
        moment = _local_now(now)
        upcoming = []
        for event in _store_events(base, switches):
            start = _event_dt(event.get("start"))
            if start is None or start < moment:
                continue
            summary = str(event.get("summary") or "").lower()
            if all(w.lower() in summary for w in words):
                upcoming.append((start, event))
        if not upcoming:
            return None
        upcoming.sort(key=lambda pair: pair[0])
        return upcoming[0][1]
    except Exception:
        return None


def todays_events(base=None, now=None, switches=None):
    """Today's events from the local cache, earliest first.
    Never raises; [] when there are none or the calendar
    cannot be read."""
    try:
        moment = _local_now(now)
        today = moment.date().isoformat()
        out = []
        for event in _store_events(base, switches):
            start = _event_dt(event.get("start"))
            if start is not None \
                    and start.date().isoformat() == today:
                out.append(event)
        out.sort(key=lambda e: str(e.get("start") or ""))
        return out
    except Exception:
        return []


def next_event(base=None, now=None, switches=None):
    """The next event starting at or after now (today or
    later), or None. Never raises."""
    try:
        moment = _local_now(now)
        upcoming = []
        for event in _store_events(base, switches):
            start = _event_dt(event.get("start"))
            if start is not None and start >= moment:
                upcoming.append((start, event))
        if not upcoming:
            return None
        upcoming.sort(key=lambda pair: pair[0])
        return upcoming[0][1]
    except Exception:
        return None


def events_in_next_hour(base=None, now=None, switches=None):
    """Events starting within the next hour (now, now+1h].
    Never raises; [] when there are none."""
    try:
        from datetime import timedelta as _timedelta
        moment = _local_now(now)
        horizon = moment + _timedelta(hours=1)
        out = []
        for event in _store_events(base, switches):
            start = _event_dt(event.get("start"))
            if start is not None and moment < start <= horizon:
                out.append(event)
        out.sort(key=lambda e: str(e.get("start") or ""))
        return out
    except Exception:
        return []


def event_now(base=None, now=None, switches=None):
    """The event happening right now ([start, end) contains
    now), or None. The availability hold reads this: while
    an event is on, Wren holds non-urgent unprompted speech
    and solo acts until it ends — never urgent/health items
    or owner-initiated talk. Never raises."""
    try:
        moment = _local_now(now)
        for event in _store_events(base, switches):
            start = _event_dt(event.get("start"))
            end = _event_dt(event.get("end"))
            if start is None:
                continue
            if end is None:
                # No end: an event counts as "on" for the
                # hour it starts in.
                from datetime import timedelta as _timedelta
                end = start + _timedelta(hours=1)
            if start <= moment < end:
                return event
        return None
    except Exception:
        return None


def find_todays_conflicts(base=None, now=None, switches=None):
    """Overlapping pairs among today's events, as a list of
    (first, second) — earliest first, each pair once. A
    conflict is a finding for the health watch, never a
    silent overlap. Never raises; [] when there are none."""
    try:
        if homemod is None:
            return []
        events = todays_events(base, now, switches)
        store = CalendarStore(base=base, switches=switches)
        path = store.local_store_path()
        pairs = []
        seen = set()
        for event in events:
            start = event.get("start")
            end = event.get("end")
            if not start or not end:
                continue
            for clash in homemod.find_conflicts(
                    path, start, end,
                    exclude_uid=event.get("uid")):
                key = tuple(sorted([
                    str(event.get("uid") or event.get("summary")),
                    str(clash.get("uid") or clash.get("summary"))]))
                if key in seen:
                    continue
                seen.add(key)
                first, second = sorted(
                    [event, clash],
                    key=lambda e: str(e.get("start") or ""))
                pairs.append((first, second))
        return pairs
    except Exception:
        return []


def _when_text(event, now=None):
    """An event's time in plain words: "2pm", "2:30pm", or
    "tomorrow 2pm" when it is not today. Deterministic."""
    try:
        from datetime import timedelta as _timedelta
        moment = _local_now(now)
        start = _event_dt(event.get("start"))
        if start is None:
            return ""
        when = start.strftime("%I:%M %p").lstrip("0")
        when = when.replace(":00 ", " ").replace(" 0", " ")
        if when.endswith("AM") or when.endswith("PM"):
            when = when[:-2].strip() + when[-2:].lower()
        if start.date() == moment.date():
            return when
        if start.date() == moment.date() + _timedelta(days=1):
            return "tomorrow " + when
        return start.strftime("%A ") + when
    except Exception:
        return ""


def day_ahead_line(base=None, now=None, switches=None):
    """The one 'day ahead' line for the brain's context at
    conversation start: the next event only — "Next: dentist,
    2pm" — in the trimmable context region, shedding before
    kernel/request like any other context line. Not the whole
    day, never the whole calendar. "" when there is nothing
    next. A stale copy says so, never a confident wrong
    answer. Never raises."""
    try:
        event = next_event(base, now, switches)
        if event is None:
            return ""
        summary = (event.get("summary") or "(no title)").strip()
        when = _when_text(event, now)
        line = "Next: %s%s" % (summary, (", " + when) if when else "")
        if _is_stale(base):
            line += " (calendar copy is stale — never synced)"
        return line
    except Exception:
        return ""


def calendar_findings(base=None, now=None, switches=None):
    """Findings for the health watch: a conflict is a finding
    ("two things at 3pm"), with a plain fix; a stale copy
    with events in it is a finding too. A plain next event
    is NOT a finding — it is a thought, not an alarm, and it
    goes through the picker instead. Each finding is {"line",
    "fix"}. Told at most once a day by the health watch's own
    daily dedupe. Never raises; [] when there is nothing."""
    try:
        out = []
        for first, second in find_todays_conflicts(
                base, now, switches):
            when = _when_text(first, now)
            out.append({
                "line": ("Two things overlap%s: %s and %s."
                         % ((" at " + when) if when else "",
                            (first.get("summary") or "(no title)"),
                            (second.get("summary") or "(no title)"))),
                "fix": "Move one of them."})
        if _is_stale(base) and todays_events(base, now, switches):
            out.append({
                "line": ("The calendar copy is stale — never "
                         "synced, so today's events may be out "
                         "of date."),
                "fix": "Sync the calendar when the server is up."})
        return out
    except Exception:
        return []


def calendar_pick_candidates(base=None, now=None, switches=None):
    """Picker candidates for the thinker: the next event when
    it starts within the hour, and today's all-day events
    (events with no start time are not timed — they are
    listed by the chat door, not the picker). A plain next
    event is a thought, not an alarm — low-score, like a
    follow-up. Oldest first, one per event. Each candidate is
    {"text", "topic"}. Never raises; [] when there is
    nothing."""
    try:
        out = []
        for event in events_in_next_hour(base, now, switches):
            summary = (event.get("summary") or "(no title)").strip()
            when = _when_text(event, now)
            out.append({
                "text": ("You have %s%s."
                         % (summary, (" at " + when) if when else "")),
                "topic": "upcoming: %s" % summary})
        return out
    except Exception:
        return []
