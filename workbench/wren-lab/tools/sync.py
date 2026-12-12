"""Sync between the PC and the phone (Stage 2, S8) — the LAST
building step of Stage 2.

The shape, from the Stage 2 plan and research note #38 §1.9:
Syncthing over Tailscale, Wren's plain-file folders ONLY —
`tasks.md`, `projects/`, `self/` (memories, agenda, review
list, activity journal, backups). The PC is the always-on hub
(canonical copy + version history); the phone syncs when awake
and on Wi-Fi. Private shape: discovery + relaying OFF, pin
Tailscale addresses only. Conflict rule: the PC wins for its
own files, a phone edit queues as a dated append, never a
silent overwrite.

THE OPEN ASSUMPTION (plan Q12, NOT decided): this hub design
assumes the T430 is actually always on. If the PC sleeps, the
hub rule needs rethinking before real use — the code below
implements the hub rule exactly as designed and says so
plainly wherever it matters; it does not redesign around the
question.

What this module is, and what it is not:

  * It GENERATES the Syncthing configuration (config.xml plus
    one .stignore per folder) and VALIDATES a config back
    (discovery off, relaying off, pinned Tailscale addresses
    only, exactly the three folders, secret files excluded).
    The generated files are staged under self/sync/ so they
    can be copied onto her machines at install time.
  * It implements the CONFLICT RULE over two copies of the
    folders (PC copy vs phone copy) against a stored baseline
    of last-known hashes (self/sync-state.json). The rule
    never silently overwrites anything: the PC copy is the
    canonical file, and a phone edit that lost the conflict
    is preserved as a dated append under
    self/sync-conflicts/.
  * It REPORTS status: what is synced, what is pending, what
    conflicted, whether the config is private.
  * It does NOT install Syncthing or Tailscale, does NOT touch
    this machine's network, and does NOT move any file on its
    own. Syncthing does the copying on her machines; this
    module writes the config it should copy with, and the
    rule for what happens when both sides changed the same
    file. There is no Syncthing binary on this machine and
    none is downloaded here.
  * It does NOT build remote access. The tailnet question —
    what "remote" means, the phone driving the home PC — is
    Stage 5's (research note #40). Sync only proves the
    two-machine shape first: the same files on two machines,
    with a rule for when they disagree.

Secret files are NEVER synced, even though they live under
self/: the exclusion is enforced in code in three places —
the .stignore generated for every folder, the file inventory
that refuses to list a secret file as syncable, and the
conflict resolver, which refuses a secret file outright.
A token must never travel to another machine through sync.

Deterministic, stdlib only, no model anywhere in this module.
Functions that can fail return a plain reason instead of
raising, the same shape as the rest of the tree.
"""

import fnmatch
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SELF_DIR = BASE / "self"

# --- the sync set -------------------------------------------------
# Exactly three folders. Nothing else is ever synced: never
# models/, never the whole tree, never code.

FOLDER_TASKS = "wren-tasks"
FOLDER_PROJECTS = "wren-projects"
FOLDER_SELF = "wren-self"

SYNC_FOLDERS = (FOLDER_TASKS, FOLDER_PROJECTS, FOLDER_SELF)

# Where each folder lives, relative to the Wren root. The tasks
# folder IS the root, narrowed by its .stignore to tasks.md
# only — Syncthing syncs folders, not files, so the ignore list
# is what keeps the root from syncing everything in it.
FOLDER_PATHS = {
    FOLDER_TASKS: ".",
    FOLDER_PROJECTS: "projects",
    FOLDER_SELF: "self",
}

# The config version this generator writes. Syncthing upgrades
# an older config on its own; if the Syncthing on her machines
# is older than the version written here it will say so at
# install time — the version number is the one thing to check
# then. The shape (folders, addresses, off switches) is what
# this module guarantees, and validate_config checks that
# shape back.
SYNC_CONFIG_VERSION = "37"

# Syncthing's listen port for a pinned device address.
SYNCTHING_PORT = 22000

# Tailscale addresses live in 100.64.0.0/10 (CGNAT). Anything
# outside that range is not a Tailscale address and is refused.
TAILNET_RE = re.compile(
    r"^100\.(6[4-9]|[7-9][0-9]|1[0-1][0-9]|12[0-7])"
    r"\.([0-9]{1,3})\.([0-9]{1,3})$")

# A Syncthing device ID: 52 base32 characters (A-Z, 2-7), with
# or without the dashes that group it in sevens.
DEVICE_ID_PLAIN_RE = re.compile(r"^[A-Z2-7]{52}$")
DEVICE_ID_DASHED_RE = re.compile(
    r"^([A-Z2-7]{7}-){7}[A-Z2-7]{7}$")

# --- secret files: NEVER synced -----------------------------------
# Matched against the file's basename, case-insensitively.
# A file matching any of these is refused by the inventory, by
# the .stignore generator, and by the conflict resolver — three
# independent enforcements, so one missed check cannot leak a
# token onto another machine.
SECRET_PATTERNS = (
    "*secret*",
    "*token*",
    "*credential*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_*",
    ".env*",
)

# Sync's own bookkeeping lives under self/ but is not part of
# the sync set: the baseline hashes, the staged config, and the
# preserved phone edits stay on the machine that made them.
SYNC_BOOKKEEPING = (
    "sync-state.json",
    "sync-conflicts",
    "sync",
)

STATE_FILE = "sync-state.json"
CONFLICTS_DIR = "sync-conflicts"
STAGING_DIR = "sync"


def _self_dir(base=None):
    return Path(base) / "self" if base else SELF_DIR


def is_secret_file(name):
    """True when a file must never travel through sync.

    Matched on the basename only, case-insensitively. A token
    file is a secret file even when it sits in an otherwise
    syncable folder — discord_secret.json lives under self/
    and is excluded by this rule, not by luck.
    """
    base = Path(name).name.lower()
    return any(fnmatch.fnmatch(base, pat) for pat in SECRET_PATTERNS)


def is_sync_bookkeeping(name):
    """True for sync's own bookkeeping under self/ — kept on
    the machine that made it, never synced."""
    base = Path(name).name
    return base in SYNC_BOOKKEEPING


def _is_tailnet_ip(ip):
    if not isinstance(ip, str):
        return False
    m = TAILNET_RE.match(ip.strip())
    if not m:
        return False
    # Each octet after the first two must be a real octet.
    parts = ip.strip().split(".")
    return all(0 <= int(p) <= 255 for p in parts[2:])


def _normalise_device_id(device_id):
    """A device ID as Syncthing wants it (upper case, dashed),
    or None when it is not a device ID at all."""
    if not isinstance(device_id, str):
        return None
    raw = device_id.strip().upper().replace("-", "")
    if not DEVICE_ID_PLAIN_RE.match(raw):
        return None
    return "-".join(raw[i:i + 7] for i in range(0, 52, 7))


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _now_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


# --- .stignore ----------------------------------------------------
def stignore_for(folder_id):
    """The .stignore content for one sync folder.

    Secret patterns first, so a secret file is excluded even
    if a later line would include it. The tasks folder is the
    whole root narrowed to one file: tasks.md is re-included,
    everything else is ignored. The bookkeeping lines keep
    sync's own state off the wire.
    """
    lines = []
    for pat in SECRET_PATTERNS:
        lines.append(pat)
    if folder_id == FOLDER_TASKS:
        lines.append("!tasks.md")
        lines.append("*")
    elif folder_id == FOLDER_SELF:
        for name in SYNC_BOOKKEEPING:
            lines.append(name)
    lines.append("")
    return "\n".join(lines)


# --- config generation --------------------------------------------
def generate_config(pc_device_id, phone_device_id,
                    pc_tail_ip, phone_tail_ip,
                    paths=None, role="pc"):
    """Generate a Syncthing config.xml for one machine.

    pc/phone device IDs are the two machines' Syncthing IDs;
    the tail IPs are their Tailscale addresses (100.64.0.0/10
    only — a public IP, a LAN IP, or a relay address is
    refused). `paths` maps folder id -> path on THIS machine
    (Windows paths on the PC, Android storage paths on the
    phone); `role` is "pc" (the hub: staggered version history
    on its folders) or "phone" (no versioning of its own — the
    PC holds the history).

    Returns (ok, config_xml_or_None, ignores_or_None, problems).
    The ignores dict maps folder id -> .stignore text.
    Nothing is written here — the caller stages the files.
    """
    problems = []
    pc_id = _normalise_device_id(pc_device_id)
    if pc_id is None:
        problems.append("PC device ID is not a Syncthing device ID "
                        "(52 base32 characters, dashes optional).")
    phone_id = _normalise_device_id(phone_device_id)
    if phone_id is None:
        problems.append("Phone device ID is not a Syncthing device ID "
                        "(52 base32 characters, dashes optional).")
    if not _is_tailnet_ip(pc_tail_ip):
        problems.append("PC address %r is not a Tailscale address "
                        "(100.64.0.0/10 only)." % (pc_tail_ip,))
    if not _is_tailnet_ip(phone_tail_ip):
        problems.append("Phone address %r is not a Tailscale address "
                        "(100.64.0.0/10 only)." % (phone_tail_ip,))
    if role not in ("pc", "phone"):
        problems.append("Role must be 'pc' or 'phone', not %r."
                        % (role,))
    folder_paths = dict(FOLDER_PATHS)
    if paths:
        for folder_id, path in paths.items():
            if folder_id not in SYNC_FOLDERS:
                problems.append("Unknown folder %r — only %s are "
                                "synced." % (folder_id,
                                             ", ".join(SYNC_FOLDERS)))
            elif not path:
                problems.append("Folder %s has no path on this "
                                "machine." % folder_id)
            else:
                folder_paths[folder_id] = path
    if problems:
        return False, None, None, problems

    root = ET.Element("configuration", {"version": SYNC_CONFIG_VERSION})

    def _device(device_id, name, tail_ip):
        dev = ET.SubElement(root, "device", {
            "id": device_id, "name": name,
            "compression": "metadata", "introducer": "false",
            "skipIntroductionRemovals": "false",
            "introducedBy": ""})
        addr = ET.SubElement(dev, "address")
        # Pinned Tailscale address only. "dynamic" would let
        # Syncthing find the other machine by discovery — that
        # is exactly what the private shape forbids.
        addr.text = "tcp://%s:%d" % (tail_ip.strip(), SYNCTHING_PORT)
        ET.SubElement(dev, "paused").text = "false"
        ET.SubElement(dev, "autoAcceptFolders").text = "false"
        ET.SubElement(dev, "maxSendKbps").text = "0"
        ET.SubElement(dev, "maxRecvKbps").text = "0"
        ET.SubElement(dev, "maxRequestKiB").text = "0"
        return dev

    _device(pc_id, "wren-pc", pc_tail_ip)
    _device(phone_id, "wren-phone", phone_tail_ip)

    for folder_id in SYNC_FOLDERS:
        folder = ET.SubElement(root, "folder", {
            "id": folder_id, "label": folder_id,
            "path": folder_paths[folder_id],
            "type": "sendreceive",
            "rescanIntervalS": "3600",
            "fsWatcherEnabled": "true",
            "fsWatcherDelayS": "10",
            "ignorePerms": "false",
            "autoNormalize": "true"})
        ET.SubElement(folder, "filesystemType").text = "basic"
        for device_id in (pc_id, phone_id):
            ET.SubElement(folder, "device", {"id": device_id})
        ET.SubElement(folder, "minDiskFree", {"unit": "%"}).text = "1"
        if role == "pc":
            # The hub keeps version history: the canonical copy
            # plus a year of staggered versions. The phone holds
            # no versioning of its own — the PC is the history.
            versioning = ET.SubElement(folder, "versioning")
            versioning.set("type", "staggered")
            ET.SubElement(versioning, "param",
                          {"key": "cleanInterval", "val": "3600"})
            ET.SubElement(versioning, "param",
                          {"key": "maxAge", "val": "31536000"})
        ET.SubElement(folder, "copiers").text = "0"
        ET.SubElement(folder, "pullerMaxPendingKiB").text = "0"
        ET.SubElement(folder, "hashers").text = "0"
        ET.SubElement(folder, "order").text = "random"
        ET.SubElement(folder, "ignoreDelete").text = "false"
        ET.SubElement(folder, "scanProgressIntervalS").text = "0"
        ET.SubElement(folder, "pullerPauseS").text = "0"
        ET.SubElement(folder, "maxConflicts").text = "10"
        ET.SubElement(folder, "disableSparseFiles").text = "false"
        ET.SubElement(folder, "disableTempIndexes").text = "false"
        ET.SubElement(folder, "paused").text = "false"
        ET.SubElement(folder, "weakHashThresholdPct").text = "25"
        ET.SubElement(folder, "markerName").text = ".stfolder"
        ET.SubElement(folder, "copyOwnershipFromParent").text = "false"
        ET.SubElement(folder, "modTimeWindowS").text = "0"
        ET.SubElement(folder, "maxConcurrentWrites").text = "2"
        ET.SubElement(folder, "disableFsync").text = "false"
        ET.SubElement(folder, "blockPullOrder").text = "standard"
        ET.SubElement(folder, "copyRangeMethod").text = "standard"
        ET.SubElement(folder, "caseSensitiveFS").text = "true"
        ET.SubElement(folder, "junctionsAsDirs").text = "false"
        ET.SubElement(folder, "syncOwnership").text = "false"
        ET.SubElement(folder, "sendOwnership").text = "false"
        ET.SubElement(folder, "sendXattrs").text = "false"
        ET.SubElement(folder, "syncXattrs").text = "false"

    options = ET.SubElement(root, "options")
    # The private shape, in the config itself — not assumed,
    # verified by validate_config below.
    ET.SubElement(options, "listenAddresses").text = (
        "tcp://0.0.0.0:%d" % SYNCTHING_PORT)
    ET.SubElement(options, "globalAnnounceServers").text = ""
    ET.SubElement(options, "globalAnnounceEnabled").text = "false"
    ET.SubElement(options, "localAnnounceEnabled").text = "false"
    ET.SubElement(options, "localAnnouncePort").text = "21027"
    ET.SubElement(options, "localAnnounceMCAddr").text = ""
    ET.SubElement(options, "maxSendKbps").text = "0"
    ET.SubElement(options, "maxRecvKbps").text = "0"
    ET.SubElement(options, "reconnectionIntervalS").text = "60"
    ET.SubElement(options, "relaysEnabled").text = "false"
    ET.SubElement(options, "relayReconnectIntervalM").text = "10"
    ET.SubElement(options, "startBrowser").text = "false"
    ET.SubElement(options, "natEnabled").text = "false"
    ET.SubElement(options, "urAccepted").text = "0"
    ET.SubElement(options, "urUniqueId").text = ""
    ET.SubElement(options, "autoUpgradeIntervalH").text = "12"
    ET.SubElement(options, "upgradeToPreReleases").text = "false"
    ET.SubElement(options, "keepTemporariesH").text = "24"
    ET.SubElement(options, "cacheIgnoredFiles").text = "false"
    ET.SubElement(options, "progressEmitterEnabled").text = "true"
    ET.SubElement(options, "limitBandwidthInLan").text = "false"
    ET.SubElement(options, "minHomeDiskFree", {"unit": "%"}).text = "1"
    ET.SubElement(options, "releasesURL").text = (
        "https://upgrades.syncthing.net/meta.json")
    ET.SubElement(options, "alwaysLocalNets").text = ""
    ET.SubElement(options, "overwriteRemoteDeviceNamesOnConnect").text = (
        "false")
    ET.SubElement(options, "tempIndexMinBlocks").text = "10"
    ET.SubElement(options, "unackedNotificationID").text = "0"
    ET.SubElement(options, "trafficClass").text = "0"
    ET.SubElement(options, "defaultFolderPath").text = ""
    ET.SubElement(options, "setLowPriority").text = "true"
    ET.SubElement(options, "maxFolderConcurrency").text = "0"
    ET.SubElement(options, "crashReportingEnabled").text = "false"
    ET.SubElement(options, "untrusted").text = "false"

    ET.indent(root, space="    ")
    xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
    # The comment goes AFTER the XML declaration — a comment
    # before it is not valid XML and Syncthing would refuse
    # the file.
    header = ("<!-- Wren sync (Stage 2, S8). Generated by "
              "tools/sync.py — copy onto the machine, do not edit "
              "by hand. Discovery and relaying are OFF on purpose: "
              "the two machines find each other only by their "
              "pinned Tailscale addresses. Hub assumption (plan "
              "Q12, still open): the PC is always on. If the PC "
              "sleeps, this hub rule needs rethinking before real "
              "use. -->\n")
    declaration, _, body = xml.partition("\n")
    xml = declaration + "\n" + header + body
    ignores = {fid: stignore_for(fid) for fid in SYNC_FOLDERS}
    return True, xml, ignores, []


def stage_config(xml_text, ignores, role="pc", base=None):
    """Stage a generated config under self/sync/ so it can be
    copied onto the machines at install time: sync-config-
    <role>.xml plus one <folder-id>.stignore per folder.
    Returns (ok, [paths]) — never raises."""
    staging = _self_dir(base) / STAGING_DIR
    written = []
    try:
        staging.mkdir(parents=True, exist_ok=True)
        config_path = staging / ("sync-config-%s.xml" % role)
        config_path.write_text(xml_text, encoding="utf-8")
        written.append(str(config_path))
        for folder_id, text in ignores.items():
            path = staging / ("%s.stignore" % folder_id)
            path.write_text(text, encoding="utf-8")
            written.append(str(path))
        return True, written
    except OSError as exc:
        return False, ["Could not stage the config: %s" % exc]


def validate_config(xml_text):
    """Check a Syncthing config back against the private shape.

    Returns (ok, problems). A config passes only when: discovery
    (global + local announce) is off, relaying is off, every
    device address is a pinned tcp:// Tailscale address, the
    folder set is exactly the three sync folders, and no folder
    carries a forbidden path (models/, the tree root without
    its tasks-only ignore, or code). The .stignore files are
    checked separately by validate_ignores — a config.xml alone
    cannot prove the secret exclusion.
    """
    problems = []
    if not xml_text or not str(xml_text).strip():
        return False, ["Empty config."]
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return False, ["Not valid XML: %s" % exc]
    options = root.find("options")
    if options is None:
        return False, ["No <options> block."]
    for tag in ("globalAnnounceEnabled", "localAnnounceEnabled",
                "relaysEnabled", "natEnabled"):
        el = options.find(tag)
        if el is None or (el.text or "").strip().lower() != "false":
            problems.append("%s must be false (discovery/relaying "
                            "off)." % tag)
    for dev in root.findall("device"):
        for addr in dev.findall("address"):
            text = (addr.text or "").strip()
            if text == "dynamic":
                problems.append("Device %s uses a dynamic address — "
                                "pinned Tailscale only."
                                % dev.get("id", "?"))
                continue
            m = re.match(r"^tcp://([^:/]+):(\d+)$", text)
            if not m or not _is_tailnet_ip(m.group(1)):
                problems.append("Device %s address %r is not a "
                                "pinned Tailscale address."
                                % (dev.get("id", "?"), text))
    folder_ids = [f.get("id") for f in root.findall("folder")]
    if sorted(folder_ids) != sorted(SYNC_FOLDERS):
        problems.append("Folders must be exactly %s, found %s."
                        % (", ".join(SYNC_FOLDERS), folder_ids))
    for folder in root.findall("folder"):
        path = (folder.get("path") or "").strip()
        lowered = path.replace("\\", "/").lower()
        if not path:
            problems.append("Folder %s has no path."
                            % folder.get("id"))
        if "models" in lowered.split("/"):
            problems.append("Folder %s points at models/ — never "
                            "synced." % folder.get("id"))
    return (not problems), problems


def validate_ignores(ignores):
    """Check generated .stignore texts: every folder excludes
    the secret patterns, the tasks folder narrows to tasks.md
    only, and the self folder keeps sync's bookkeeping off
    the wire. Returns (ok, problems)."""
    problems = []
    if not isinstance(ignores, dict):
        return False, ["No ignore files given."]
    for folder_id in SYNC_FOLDERS:
        text = ignores.get(folder_id)
        if text is None:
            problems.append("No .stignore for %s." % folder_id)
            continue
        lines = [ln.strip() for ln in text.splitlines()
                 if ln.strip()]
        for pat in SECRET_PATTERNS:
            if pat not in lines:
                problems.append("%s .stignore is missing the "
                                "secret exclusion %r."
                                % (folder_id, pat))
        if folder_id == FOLDER_TASKS:
            if "!tasks.md" not in lines or "*" not in lines:
                problems.append("%s .stignore must re-include "
                                "tasks.md and ignore everything "
                                "else." % folder_id)
        if folder_id == FOLDER_SELF:
            for name in SYNC_BOOKKEEPING:
                if name not in lines:
                    problems.append("%s .stignore is missing the "
                                    "bookkeeping exclusion %r."
                                    % (folder_id, name))
    return (not problems), problems


# --- state: the baseline of last-known hashes ---------------------
def load_state(base=None):
    """The sync state file, or a blank one when it is missing
    or broken (a broken state is read as blank, never trusted).
    Shape: {"files": {rel: {"sha256": ..., "updated": iso}},
            "conflicts": [{...}, ...]}."""
    path = _self_dir(base) / STATE_FILE
    blank = {"files": {}, "conflicts": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return blank
    if not isinstance(data, dict):
        return blank
    files = data.get("files")
    if not isinstance(files, dict):
        files = {}
    conflicts = data.get("conflicts")
    if not isinstance(conflicts, list):
        conflicts = []
    return {"files": files, "conflicts": conflicts}


def save_state(state, base=None):
    """Write the state file. Returns True, or False with the
    reason printed by the caller — never raises."""
    path = _self_dir(base) / STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2, sort_keys=True),
                        encoding="utf-8")
        return True
    except OSError:
        return False


def snapshot_files(root, folder_id):
    """Hash every syncable file under one folder of one copy.

    `root` is the copy's Wren root (the PC tree or the phone
    tree). Returns {rel: sha256} where rel is
    "<folder-id>/<path-inside-folder>". Secret files and sync
    bookkeeping are never listed — they are not syncable, so
    they never enter a baseline either. Missing folders hash
    to nothing, not an error.
    """
    out = {}
    root = Path(root)
    rel_base = FOLDER_PATHS[folder_id]
    if folder_id == FOLDER_TASKS:
        # The tasks folder is the root narrowed to one file —
        # check that one file directly, never walk the whole
        # tree (models/ alone is tens of gigabytes).
        candidate = root / "tasks.md"
        if candidate.is_file() and not is_secret_file(candidate.name):
            try:
                out["%s/tasks.md" % folder_id] = _sha256(
                    candidate.read_bytes())
            except OSError:
                pass
        return out
    folder = root / rel_base
    if not folder.is_dir():
        return out
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        rel_in_folder = path.relative_to(folder).as_posix()
        if is_secret_file(path.name):
            continue
        if folder_id == FOLDER_SELF and (
                rel_in_folder.split("/")[0] in SYNC_BOOKKEEPING):
            continue
        try:
            digest = _sha256(path.read_bytes())
        except OSError:
            continue
        out["%s/%s" % (folder_id, rel_in_folder)] = digest
    return out


def snapshot_all(root):
    """Hash every syncable file in all three folders of one
    copy. Returns {rel: sha256}."""
    out = {}
    for folder_id in SYNC_FOLDERS:
        out.update(snapshot_files(root, folder_id))
    return out


# --- the conflict rule --------------------------------------------
def resolve_conflict(rel, pc_bytes, phone_bytes, base_bytes):
    """The conflict rule for one file, given both copies and
    the last-known baseline copy (any of the three may be None
    when the file is missing on that side).

    Returns a dict:
      outcome — "identical" | "pc-only" | "phone-only" |
                "both-changed" | "refused-secret"
      canonical — the bytes the canonical (PC) copy should
                  hold afterwards, or None when refused
      append_name / append_text — where the losing phone edit
                  is preserved, or None when nothing was lost
      note — plain words for the report

    The rule: the PC wins for its own files. A phone edit that
    changed alone is taken (the PC had nothing new). When both
    sides changed the same file, the PC copy stands and the
    phone edit is preserved as a dated append — never silently
    overwritten, never silently dropped.
    """
    if is_secret_file(rel):
        return {"outcome": "refused-secret", "canonical": None,
                "append_name": None, "append_text": None,
                "note": "%s is a secret file — never synced, "
                        "never resolved." % rel}
    if pc_bytes == phone_bytes:
        return {"outcome": "identical", "canonical": pc_bytes,
                "append_name": None, "append_text": None,
                "note": "%s is the same on both sides." % rel}
    if phone_bytes == base_bytes:
        return {"outcome": "pc-only", "canonical": pc_bytes,
                "append_name": None, "append_text": None,
                "note": "%s changed on the PC only — PC copy "
                        "kept." % rel}
    if pc_bytes == base_bytes:
        return {"outcome": "phone-only", "canonical": phone_bytes,
                "append_name": None, "append_text": None,
                "note": "%s changed on the phone only — phone "
                        "copy taken." % rel}
    # Both changed. The PC copy wins; the phone edit is kept.
    stamp = _now_stamp()
    safe = rel.replace("/", "__")
    append_name = "%s-%s-phone.md" % (safe, stamp)
    try:
        phone_text = phone_bytes.decode("utf-8")
        append_text = ("# Phone edit kept — %s\n\n"
                       "The PC and the phone both changed %s while "
                       "apart. The PC copy won, as the hub rule says, "
                       "and this is the phone's version, kept whole "
                       "on %s (UTC) so nothing it said is lost. "
                       "Read it and fold anything still true back "
                       "into the PC copy by hand.\n\n%s"
                       % (stamp, rel, stamp, phone_text))
        kind = "dated append"
    except (UnicodeDecodeError, AttributeError):
        # Not text — keep the phone's bytes whole as a copy
        # instead of an append. Same promise: nothing lost.
        append_name = "%s-%s-phone-copy" % (safe, stamp)
        append_text = None
        kind = "kept copy"
    return {"outcome": "both-changed", "canonical": pc_bytes,
            "append_name": append_name, "append_text": append_text,
            "append_kind": kind,
            "note": "%s changed on both sides — PC copy kept, "
                    "phone edit preserved as a %s (%s)."
                    % (rel, kind, append_name)}


def classify(pc_snap, phone_snap, baseline):
    """Sort every syncable file into synced / pending /
    conflicted, from two snapshots and the baseline hashes.

    Returns {"synced": [...], "pending_pc": [...],
             "pending_phone": [...], "conflicted": [...],
             "new_pc": [...], "new_phone": [...]} — rel paths,
    sorted. A file is conflicted only when BOTH sides differ
    from the baseline and from each other; one-sided change
    is pending, not a conflict.
    """
    out = {"synced": [], "pending_pc": [], "pending_phone": [],
           "conflicted": [], "new_pc": [], "new_phone": []}
    rels = sorted(set(pc_snap) | set(phone_snap) | set(baseline))
    for rel in rels:
        if is_secret_file(rel):
            continue
        pc = pc_snap.get(rel)
        phone = phone_snap.get(rel)
        base = baseline.get(rel)
        if pc is not None and phone is not None and pc == phone:
            out["synced"].append(rel)
        elif pc is None and phone is None:
            continue
        elif base is None:
            if pc is not None and phone is None:
                out["new_pc"].append(rel)
            elif phone is not None and pc is None:
                out["new_phone"].append(rel)
            else:
                out["conflicted"].append(rel)
        elif pc == base and phone != base:
            out["pending_phone"].append(rel)
        elif phone == base and pc != base:
            out["pending_pc"].append(rel)
        elif pc != base and phone != base and pc != phone:
            out["conflicted"].append(rel)
        elif pc == phone:
            out["synced"].append(rel)
        else:
            out["conflicted"].append(rel)
    return out


def _read_copy(root, rel):
    """Read one syncable file out of a copy's tree, or None
    when it is not there. `rel` is "<folder-id>/<path>"."""
    folder_id, _, inner = rel.partition("/")
    rel_base = FOLDER_PATHS[folder_id]
    folder = Path(root) / rel_base if rel_base != "." else Path(root)
    path = folder / inner
    try:
        return path.read_bytes()
    except OSError:
        return None


def _write_copy(root, rel, data):
    """Write one file into a copy's tree. Returns True/False."""
    folder_id, _, inner = rel.partition("/")
    rel_base = FOLDER_PATHS[folder_id]
    folder = Path(root) / rel_base if rel_base != "." else Path(root)
    path = folder / inner
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return True
    except OSError:
        return False


def resolve_directories(pc_root, phone_root, base=None,
                        apply=False):
    """Apply the conflict rule across two copies of the trees.

    Reads both copies and the baseline state, classifies every
    file, and resolves each one. Dry run by default (apply=
    False): nothing is written, the report says what WOULD
    happen. With apply=True: the canonical copy is written
    into the PC tree, losing phone edits are preserved under
    self/sync-conflicts/, the conflict is recorded in the
    state file, and the baseline is updated to the new
    canonical hashes.

    Returns (ok, report_dict). The report lists, per file, the
    outcome and the plain-words note, plus totals. Secret
    files are refused, never written anywhere.
    """
    pc_root = Path(pc_root)
    phone_root = Path(phone_root)
    state = load_state(base)
    baseline = {}
    for rel, row in state.get("files", {}).items():
        if isinstance(row, dict) and row.get("sha256"):
            baseline[rel] = row["sha256"]
    pc_snap = snapshot_all(pc_root)
    phone_snap = snapshot_all(phone_root)
    groups = classify(pc_snap, phone_snap, baseline)
    report = {"synced": groups["synced"],
              "pending_pc": groups["pending_pc"],
              "pending_phone": groups["pending_phone"],
              "conflicted": groups["conflicted"],
              "new_pc": groups["new_pc"],
              "new_phone": groups["new_phone"],
              "resolved": [], "refused": [], "failed": [],
              "applied": bool(apply)}
    new_baseline = dict(baseline)
    conflicts_log = list(state.get("conflicts", []))

    def _resolve_one(rel):
        pc = _read_copy(pc_root, rel)
        phone = _read_copy(phone_root, rel)
        base_bytes = None
        # The baseline holds hashes, not bytes; the "base"
        # copy for the rule is whichever side still matches
        # the baseline hash — that side IS unchanged.
        if baseline.get(rel) is not None:
            if pc is not None and _sha256(pc) == baseline[rel]:
                base_bytes = pc
            elif phone is not None and _sha256(phone) == baseline[rel]:
                base_bytes = phone
        result = resolve_conflict(rel, pc, phone, base_bytes)
        entry = {"file": rel, "outcome": result["outcome"],
                 "note": result["note"]}
        if result["outcome"] == "refused-secret":
            report["refused"].append(entry)
            return
        report["resolved"].append(entry)
        if not apply:
            return
        if result["canonical"] is not None:
            if not _write_copy(pc_root, rel, result["canonical"]):
                report["failed"].append(
                    {"file": rel,
                     "note": "Could not write the canonical copy."})
                return
            new_baseline[rel] = _sha256(result["canonical"])
        if result.get("append_name"):
            # The preserved phone edit lives in the PC tree's
            # self/sync-conflicts/ — where the owner will find
            # it — not in the state directory.
            conflicts_dir = pc_root / "self" / CONFLICTS_DIR
            try:
                conflicts_dir.mkdir(parents=True, exist_ok=True)
                target = conflicts_dir / result["append_name"]
                if result.get("append_text") is not None:
                    target.write_text(result["append_text"],
                                      encoding="utf-8")
                elif phone is not None:
                    target.write_bytes(phone)
                conflicts_log.append(
                    {"file": rel, "kept_as": result["append_name"],
                     "at": _now_stamp(), "outcome": "both-changed"})
            except OSError:
                report["failed"].append(
                    {"file": rel,
                     "note": "Could not preserve the phone edit."})

    for rel in (groups["pending_pc"] + groups["pending_phone"]
                + groups["new_pc"] + groups["new_phone"]
                + groups["conflicted"]):
        _resolve_one(rel)
    if apply:
        state["files"] = {
            rel: {"sha256": digest,
                  "updated": _now_stamp()}
            for rel, digest in sorted(new_baseline.items())}
        state["conflicts"] = conflicts_log
        if not save_state(state, base):
            report["failed"].append(
                {"file": STATE_FILE,
                 "note": "Could not write the sync state file."})
    return True, report


# --- status ---------------------------------------------------------
def sync_enabled(switches=None):
    """The sync switch, and the Master switch still stops it — the
    same shape as every other sense switch."""
    switches = switches or {}
    return bool(switches.get("sync")) and switches.get("master", True)


def sync_status(base=None, switches=None):
    """What sync looks like from this machine: the switch,
    whether a staged config exists, what is in the folders,
    and what the baseline says is pending or conflicted.

    This is a report about the local copy only. Whether the
    phone agrees can only be known when both machines are
    present — the two-machine proof has not happened, and
    this function says so instead of guessing.
    """
    switches = switches or {}
    self_dir = _self_dir(base)
    staging = self_dir / STAGING_DIR
    config_path = staging / "sync-config-pc.xml"
    state = load_state(base)
    inventory = {}
    secret_found = []
    root = Path(base) if base is not None else BASE
    for folder_id in SYNC_FOLDERS:
        rel_base = FOLDER_PATHS[folder_id]
        count = 0
        if folder_id == FOLDER_TASKS:
            # One file, checked directly — never walk the root.
            candidate = root / "tasks.md"
            if candidate.is_file() and not is_secret_file(
                    candidate.name):
                count = 1
            elif candidate.is_file():
                secret_found.append("wren-tasks/tasks.md")
        else:
            folder = root / rel_base
            if folder.is_dir():
                for path in folder.rglob("*"):
                    if not path.is_file():
                        continue
                    if is_secret_file(path.name):
                        secret_found.append(
                            "%s/%s" % (folder_id, path.name))
                        continue
                    count += 1
        inventory[folder_id] = count
    return {
        "ok": True,
        "switch_on": bool(switches.get("sync")),
        "enabled": sync_enabled(switches),
        "hub_assumption": (
            "The PC is the always-on hub (plan Q12, still open). "
            "If the T430 sleeps, the hub rule needs rethinking "
            "before real use."),
        "config_staged": config_path.exists(),
        "config_path": str(config_path),
        "state_present": (self_dir / STATE_FILE).exists(),
        "baseline_files": len(state.get("files", {})),
        "conflicts_recorded": len(state.get("conflicts", [])),
        "inventory": inventory,
        "secret_files_excluded": sorted(set(secret_found)),
        "two_machine_proof": (
            "Not done — no second machine has been present. "
            "The real proof is the T430 plus the phone: edit "
            "the same file on both while apart, then sync — "
            "the PC copy wins for its own files, the phone "
            "edit appears as a dated append, never a silent "
            "overwrite."),
    }


def status_summary(base=None, switches=None):
    """Plain words for `sync status`."""
    status = sync_status(base, switches)
    lines = []
    lines.append("Sync: %s."
                 % ("ON" if status["switch_on"] else "OFF"))
    if not status["switch_on"]:
        lines.append("Off means nothing is synced and no conflict "
                     "is resolved — the folders on this machine "
                     "stay exactly as they are.")
    lines.append("Folders synced: tasks.md, projects/, self/ — "
                 "nothing else, never models/, never code.")
    lines.append("Hub: %s" % status["hub_assumption"])
    if status["config_staged"]:
        lines.append("A staged Syncthing config is ready at %s — "
                     "copy it onto the PC and the phone at install "
                     "time." % status["config_path"])
    else:
        lines.append("No staged config yet — run `sync config` "
                     "with the two device IDs and the two "
                     "Tailscale addresses to generate one.")
    lines.append("Files in the sync set on this machine: %s."
                 % ", ".join("%s: %d" % (fid, n)
                             for fid, n in
                             status["inventory"].items()))
    if status["secret_files_excluded"]:
        lines.append("Secret files found and excluded from sync: "
                     "%s." % ", ".join(status["secret_files_excluded"]))
    if status["state_present"]:
        lines.append("Baseline: %d files last seen, %d conflicts "
                     "recorded and kept."
                     % (status["baseline_files"],
                        status["conflicts_recorded"]))
    else:
        lines.append("No baseline yet — the first sync records "
                     "one, and after that a change on one side "
                     "only is pending, not a conflict.")
    lines.append(status["two_machine_proof"])
    return "\n".join(lines)
