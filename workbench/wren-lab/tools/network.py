"""Network tools — own-network diagnostics and pcap analysis only.

What this module does, honestly:
- Diagnostics on the owner's own machine and own network: interface
  list (wired + wireless), routing table, link status, DNS lookup,
  ping and port checks — all from real system calls, never invented.
- WiFi scan only through `iw` or `nmcli` where they exist; when the
  tool or the permission is absent, that is said plainly and nothing
  is faked.
- Pcap file analysis with stdlib struct parsing of the pcap format:
  protocol counts, top talkers, timeline. No capture library is
  needed to read a file.
- Live capture ONLY with the owner's explicit confirmation in the
  command AND the needed privileges AND a capture tool installed.
  Otherwise it refuses plainly and explains why. Nothing here ever
  captures silently.
- Subnet maths (stdlib ipaddress) and protocol explainers (knowledge
  from this module's own text, not a live lookup).

Boundaries (see BOUNDARIES.md): ping and port checks run only
against targets in self/ALLOWED_TARGETS.txt (localhost by default).
Adding a name to that file does NOT make it authorised — written
permission from the system owner does. Nothing here scans, probes,
or captures a network the owner does not own or does not have
explicit permission for; such a request is refused plainly.

Genderless language throughout. Stdlib only — no scapy, no
third-party capture library.
"""

import ipaddress
import os
import shutil
import socket
import struct
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE / "projects"

NETWORK_TOOLS = ["ping", "ip", "iw", "nmcli", "tcpdump", "tshark",
                 "dig", "ss"]


def tool_presence():
    """Which network system tools exist on this machine, right now."""
    return {t: bool(shutil.which(t)) for t in NETWORK_TOOLS}


def _default_run(cmd, timeout=10):
    """Run one system command. Returns a small dict, never raises
    for a missing binary or a non-zero exit — the caller reports
    what happened plainly."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout)
    except FileNotFoundError:
        return {"ok": False, "returncode": None, "stdout": "",
                "stderr": "%s: command not found on this machine"
                          % cmd[0]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": None, "stdout": "",
                "stderr": "command timed out after %ss: %s"
                          % (timeout, " ".join(cmd))}
    except OSError as e:
        return {"ok": False, "returncode": None, "stdout": "",
                "stderr": "could not run %s (%s)" % (" ".join(cmd), e)}
    return {"ok": r.returncode == 0, "returncode": r.returncode,
            "stdout": r.stdout, "stderr": r.stderr}


def _run(cmd, timeout=10, run=None):
    return (run or _default_run)(cmd, timeout)


def _allowed(target):
    """Is this target in self/ALLOWED_TARGETS.txt?"""
    from tools import security

    return target in security.allowed_targets()


def _refusal(target, what):
    return {"ok": False, "refused": True,
            "reason": ("%s is not in self/ALLOWED_TARGETS.txt and no "
                       "authorised target was given. %s runs only on "
                       "systems the owner owns or has written "
                       "permission to test. %s"
                       % (target, what,
                          "Add written permission first — editing the "
                          "file alone does not authorise it."))}


# ---------------------------------------------------------------- interfaces

def _wireless_interfaces(sysfs_root="/sys/class/net"):
    """Names of interfaces with a wireless sysfs entry."""
    found = set()
    try:
        root = Path(sysfs_root)
        if not root.exists():
            return found
        for entry in root.iterdir():
            if (entry / "wireless").exists():
                found.add(entry.name)
    except OSError:
        pass
    return found


def list_interfaces(run=None, sysfs_root="/sys/class/net"):
    """Interfaces on this machine: name, kind (wired/wireless/loopback),
    state, MAC address, addresses. Real `ip` output when `ip` is
    installed; sysfs fallback when it is not."""
    wireless = _wireless_interfaces(sysfs_root)
    out = _run(["ip", "-brief", "addr"], timeout=10, run=run)
    link = _run(["ip", "-brief", "link"], timeout=10, run=run)
    if out["ok"] and link["ok"]:
        states = {}
        macs = {}
        for line in link["stdout"].splitlines():
            parts = line.split()
            if len(parts) >= 3:
                states[parts[0]] = parts[1]
                macs[parts[0]] = parts[2]
        interfaces = []
        for line in out["stdout"].splitlines():
            parts = line.split()
            if not parts:
                continue
            name = parts[0]
            addresses = [p for p in parts[2:] if "/" in p]
            if name == "lo":
                kind = "loopback"
            elif name in wireless:
                kind = "wireless"
            else:
                kind = "wired"
            interfaces.append({
                "name": name, "kind": kind,
                "state": states.get(name, "unknown"),
                "mac": macs.get(name, "unknown"),
                "addresses": addresses,
            })
        return {"ok": True, "source": "ip",
                "interfaces": interfaces}
    # Fallback: sysfs only (no addresses — `ip` is missing, and
    # that is said, not papered over).
    interfaces = []
    try:
        root = Path(sysfs_root)
        for entry in sorted(root.iterdir()):
            try:
                state = (entry / "operstate").read_text().strip()
            except OSError:
                state = "unknown"
            try:
                mac = (entry / "address").read_text().strip()
            except OSError:
                mac = "unknown"
            if entry.name == "lo":
                kind = "loopback"
            elif entry.name in wireless:
                kind = "wireless"
            else:
                kind = "wired"
            interfaces.append({
                "name": entry.name, "kind": kind, "state": state,
                "mac": mac, "addresses": [],
            })
    except OSError as e:
        return {"ok": False,
                "error": "could not list interfaces (%s)" % e,
                "interfaces": []}
    if not interfaces:
        return {"ok": False,
                "error": "no interfaces found and `ip` is not "
                         "installed here",
                "interfaces": []}
    return {"ok": True, "source": "sysfs (ip tool missing — "
            "addresses not listed)", "interfaces": interfaces}


def link_status(run=None, sysfs_root="/sys/class/net"):
    """Link state per interface: up/down, from `ip link` or sysfs."""
    info = list_interfaces(run=run, sysfs_root=sysfs_root)
    if not info["ok"]:
        return info
    links = []
    for iface in info["interfaces"]:
        state = (iface["state"] or "").upper()
        links.append({
            "name": iface["name"], "kind": iface["kind"],
            "state": iface["state"],
            "up": state in ("UP", "UNKNOWN") or "UP" in state,
        })
    return {"ok": True, "source": info["source"], "links": links}


# ------------------------------------------------------------------- routing

def _hex_le_to_ip(hex_str):
    """Little-endian hex from /proc/net/route -> dotted quad."""
    try:
        raw = bytes.fromhex(hex_str)
    except ValueError:
        return None
    return ".".join(str(b) for b in raw[::-1])


def routing_table(run=None, route_file="/proc/net/route"):
    """Routing table: `ip route` when available, else a parse of
    /proc/net/route. Each row: destination, gateway, interface."""
    out = _run(["ip", "route"], timeout=10, run=run)
    if out["ok"]:
        routes = []
        for line in out["stdout"].splitlines():
            parts = line.split()
            if not parts:
                continue
            row = {"destination": parts[0], "gateway": None,
                   "interface": None, "raw": line}
            if "via" in parts:
                row["gateway"] = parts[parts.index("via") + 1]
            if "dev" in parts:
                row["interface"] = parts[parts.index("dev") + 1]
            routes.append(row)
        return {"ok": True, "source": "ip route", "routes": routes}
    try:
        text = Path(route_file).read_text()
    except OSError as e:
        return {"ok": False, "routes": [],
                "error": "`ip` is not installed here and %s could "
                         "not be read (%s)" % (route_file, e)}
    routes = []
    lines = text.splitlines()[1:]  # skip the header line
    for line in lines:
        parts = line.split()
        if len(parts) < 8:
            continue
        dest = _hex_le_to_ip(parts[1])
        gw = _hex_le_to_ip(parts[2])
        if dest is None:
            continue
        try:
            prefix = bin(int(parts[7], 16)).count("1")
        except (ValueError, IndexError):
            prefix = None
        if dest == "0.0.0.0" and prefix in (0, None):
            shown = "default"
        elif prefix is not None:
            shown = "%s/%d" % (dest, prefix)
        else:
            shown = dest
        routes.append({
            "destination": shown,
            "gateway": None if gw == "0.0.0.0" else gw,
            "interface": parts[0],
            "raw": line,
        })
    return {"ok": True, "source": route_file, "routes": routes}


# ---------------------------------------------------------------- DNS / ping / ports

def dns_lookup(host):
    """Resolve a hostname to addresses (stdlib getaddrinfo — a real
    lookup, not a guess). A lookup is not a probe: it contacts no
    host, it only asks the resolver."""
    if not host or not isinstance(host, str):
        return {"ok": False, "error": "give a hostname to look up"}
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError) as e:
        return {"ok": False, "host": host,
                "error": "could not resolve %s (%s)" % (host, e)}
    except OSError as e:
        return {"ok": False, "host": host,
                "error": "lookup failed for %s (%s)" % (host, e)}
    seen = []
    for info in infos:
        addr = info[4][0]
        if addr not in seen:
            seen.append(addr)
    return {"ok": True, "host": host, "addresses": seen}


def ping_host(target, count=4, run=None):
    """Ping an allowed target with the system `ping` binary and
    parse its real summary. A sandbox that blocks raw sockets
    makes ping fail — that failure is reported with its real
    error, never replaced with invented numbers."""
    if not _allowed(target):
        return _refusal(target, "Ping")
    if count < 1 or count > 20:
        return {"ok": False, "error": "count must be 1–20"}
    out = _run(["ping", "-c", str(count), "-W", "2", target],
               timeout=10 + count * 2, run=run)
    if not out["ok"] and not out["stdout"]:
        return {"ok": False, "target": target,
                "error": ("ping could not run (%s)"
                          % (out["stderr"].strip() or "unknown error")),
                "raw": out["stderr"]}
    text = out["stdout"]
    sent = received = loss = None
    avg_ms = None
    for line in text.splitlines():
        if "packets transmitted" in line:
            parts = line.replace(",", "").split()
            try:
                sent = int(parts[0])
                received = int(parts[3])
                pct = next(p for p in parts if p.endswith("%"))
                loss = pct.rstrip("%")
            except (ValueError, IndexError, StopIteration):
                pass
        if line.startswith("rtt ") or "rtt min/avg/max" in line:
            try:
                avg_ms = float(line.split("=")[1].split("/")[1])
            except (ValueError, IndexError):
                pass
    if sent is None:
        return {"ok": False, "target": target,
                "error": "ping ran but its summary could not be read",
                "raw": text + out["stderr"]}
    return {"ok": received is not None and received > 0,
            "target": target, "sent": sent, "received": received,
            "loss_percent": loss, "avg_ms": avg_ms, "raw": text}


def port_check(target, port, timeout=3):
    """TCP connect to one port on an allowed target. A connect that
    succeeds means open; a refused/timeout connect means closed or
    unreachable — both are real results, measured here, not guessed."""
    if not _allowed(target):
        return _refusal(target, "Port check")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        return {"ok": False, "error": "port must be 1–65535"}
    import time

    start = time.monotonic()
    try:
        with socket.create_connection((target, port), timeout=timeout):
            ms = round((time.monotonic() - start) * 1000, 1)
            return {"ok": True, "target": target, "port": port,
                    "state": "open", "connect_ms": ms}
    except socket.timeout:
        return {"ok": True, "target": target, "port": port,
                "state": "closed/unreachable (connect timed out)",
                "connect_ms": None}
    except OSError as e:
        return {"ok": True, "target": target, "port": port,
                "state": "closed/unreachable (%s)" % e,
                "connect_ms": None}


# ----------------------------------------------------------------- wifi scan

def wifi_scan(run=None, sysfs_root="/sys/class/net"):
    """Scan for nearby WiFi networks via `iw` or `nmcli`, where
    they exist. When neither tool is installed, or this machine
    has no wireless interface, that is said plainly — no network
    list is ever invented."""
    wireless = _wireless_interfaces(sysfs_root)
    if not wireless:
        return {"ok": False, "available": False,
                "reason": "no wireless interface found on this "
                          "machine (nothing here can scan for WiFi)",
                "networks": []}
    iface = sorted(wireless)[0]
    if shutil.which("iw"):
        out = _run(["iw", "dev", iface, "scan"], timeout=30, run=run)
        if out["ok"]:
            networks = []
            current = None
            for line in out["stdout"].splitlines():
                line = line.strip()
                if line.startswith("BSS "):
                    current = {"bssid": line.split()[1],
                               "ssid": None, "signal_dbm": None,
                               "security": "open"}
                    networks.append(current)
                elif current is not None:
                    if line.startswith("SSID:"):
                        current["ssid"] = line[5:].strip()
                    elif line.startswith("signal:"):
                        try:
                            current["signal_dbm"] = float(
                                line.split()[1])
                        except (ValueError, IndexError):
                            pass
                    elif line.startswith("RSN:") or \
                            line.startswith("WPA:"):
                        current["security"] = line.split(":")[0]
            return {"ok": True, "available": True, "tool": "iw",
                    "interface": iface, "networks": networks}
        return {"ok": False, "available": False,
                "reason": ("`iw` is installed but the scan failed "
                           "(%s) — scanning usually needs privileges "
                           "this run does not have"
                           % (out["stderr"].strip() or "unknown error")),
                "networks": []}
    if shutil.which("nmcli"):
        out = _run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY",
                    "device", "wifi", "list", "--rescan", "yes"],
                   timeout=30, run=run)
        if out["ok"]:
            networks = []
            for line in out["stdout"].splitlines():
                parts = line.split(":")
                if len(parts) >= 3:
                    networks.append({
                        "ssid": parts[0],
                        "signal_percent": parts[1],
                        "security": parts[2] or "open",
                        "bssid": None, "signal_dbm": None})
            return {"ok": True, "available": True, "tool": "nmcli",
                    "interface": iface, "networks": networks}
        return {"ok": False, "available": False,
                "reason": ("`nmcli` is installed but the scan failed "
                           "(%s)"
                           % (out["stderr"].strip() or "unknown error")),
                "networks": []}
    return {"ok": False, "available": False,
            "reason": ("this machine has a wireless interface (%s) "
                       "but neither `iw` nor `nmcli` is installed "
                       "here, so no scan can run"
                       % ", ".join(sorted(wireless))),
            "networks": []}


# ------------------------------------------------------------------ diagnose

def diagnose(target="127.0.0.1", run=None):
    """Full local diagnosis: interfaces, links, routes, DNS for the
    target, ping, and port checks on 80/443. Every section reports
    its own real result or its own real failure — a failed section
    never invents a passing one."""
    result = {"target": target}
    result["interfaces"] = list_interfaces(run=run)
    result["links"] = link_status(run=run)
    result["routes"] = routing_table(run=run)
    result["dns"] = dns_lookup(target)
    result["ping"] = ping_host(target, run=run)
    result["ports"] = {p: port_check(target, p)
                       for p in (80, 443)}
    result["ok"] = all(
        (result[k].get("ok") for k in
         ("interfaces", "links", "routes", "dns", "ping")))
    return result


def format_diagnose(rep):
    """Plain-text rendering of a diagnose() report, for the screen
    and for a saved file under projects/."""
    lines = ["Network diagnosis — target %s" % rep["target"], ""]
    ifaces = rep["interfaces"]
    lines.append("Interfaces (%s):" % ifaces.get("source", "?"))
    if ifaces.get("ok"):
        for i in ifaces["interfaces"]:
            addrs = ", ".join(i["addresses"]) or "no address listed"
            lines.append("  %s [%s] %s, MAC %s, %s"
                         % (i["name"], i["kind"], i["state"],
                            i["mac"], addrs))
    else:
        lines.append("  could not list interfaces: %s"
                     % ifaces.get("error", "?"))
    routes = rep["routes"]
    lines.append("Routes (%s):" % routes.get("source", "?"))
    if routes.get("ok"):
        for r in routes["routes"]:
            lines.append("  %s via %s dev %s"
                         % (r["destination"],
                            r["gateway"] or "(direct)",
                            r["interface"] or "?"))
    else:
        lines.append("  could not read routes: %s"
                     % routes.get("error", "?"))
    dns = rep["dns"]
    lines.append("DNS: %s -> %s" % (
        dns.get("host", "?"),
        ", ".join(dns["addresses"]) if dns.get("ok")
        else "failed: %s" % dns.get("error", "?")))
    ping = rep["ping"]
    if ping.get("ok"):
        lines.append("Ping: %d/%d replies, loss %s%%, avg %s ms"
                     % (ping["received"], ping["sent"],
                        ping["loss_percent"],
                        ping["avg_ms"] if ping["avg_ms"] is not None
                        else "?"))
    else:
        lines.append("Ping: failed — %s"
                     % (ping.get("reason") or ping.get("error", "?")))
    for port, res in rep["ports"].items():
        lines.append("Port %d on %s: %s"
                     % (port, rep["target"],
                        res.get("state") or res.get("reason")
                        or res.get("error", "?")))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------- pcap

_PCAP_MAGICS = {
    b"\xd4\xc3\xb2\xa1": ("<", 1e-6),   # little-endian, microseconds
    b"\xa1\xb2\xc3\xd4": (">", 1e-6),   # big-endian, microseconds
    b"\x4d\x3c\xb2\xa1": ("<", 1e-9),   # little-endian, nanoseconds
    b"\xa1\xb2\x3c\x4d": (">", 1e-9),   # big-endian, nanoseconds
}

# linktype -> name (only the ones this parser really handles)
_LINKTYPES = {1: "Ethernet", 101: "Raw IP", 108: "Loopback",
              0: "Loopback", 113: "Linux cooked v1"}
_IP_PROTO_NAMES = {1: "icmp", 6: "tcp", 17: "udp"}

MAX_PCAP_BYTES = 256 * 1024 * 1024


def _parse_ipv4(data):
    """Parse an IPv4 header. Returns a dict or None when too short."""
    if len(data) < 20:
        return None
    ihl = (data[0] & 0x0F) * 4
    if len(data) < ihl:
        return None
    proto = data[9]
    src = socket.inet_ntoa(data[12:16])
    dst = socket.inet_ntoa(data[16:20])
    sport = dport = None
    if proto in (6, 17) and len(data) >= ihl + 4:
        sport, dport = struct.unpack(">HH", data[ihl:ihl + 4])
    return {"version": 4, "protocol": _IP_PROTO_NAMES.get(proto, "other"),
            "proto_num": proto, "src": src, "dst": dst,
            "src_port": sport, "dst_port": dport}


def _parse_ipv6(data):
    """Parse an IPv6 header. Returns a dict or None when too short."""
    if len(data) < 40:
        return None
    proto = data[6]
    src = socket.inet_ntop(socket.AF_INET6, data[8:24])
    dst = socket.inet_ntop(socket.AF_INET6, data[24:40])
    sport = dport = None
    if proto in (6, 17) and len(data) >= 44:
        sport, dport = struct.unpack(">HH", data[40:44])
    return {"version": 6, "protocol": _IP_PROTO_NAMES.get(proto, "other"),
            "proto_num": proto, "src": src, "dst": dst,
            "src_port": sport, "dst_port": dport}


def _packet_from_link(linktype, data):
    """Strip the link header. Returns (ip_info_dict_or_None, kind)."""
    if linktype == 1:  # Ethernet
        if len(data) < 14:
            return None, "truncated"
        ethertype = struct.unpack(">H", data[12:14])[0]
        payload = data[14:]
        if ethertype == 0x0800:
            return _parse_ipv4(payload), "ip"
        if ethertype == 0x86DD:
            return _parse_ipv6(payload), "ip"
        if ethertype == 0x0806:
            return None, "arp"
        return None, "non-ip"
    if linktype == 113:  # Linux cooked v1: 16-byte header
        if len(data) < 16:
            return None, "truncated"
        ethertype = struct.unpack(">H", data[14:16])[0]
        payload = data[16:]
        if ethertype == 0x0800:
            return _parse_ipv4(payload), "ip"
        if ethertype == 0x86DD:
            return _parse_ipv6(payload), "ip"
        return None, "non-ip"
    if linktype in (0, 108):  # loopback: 4-byte address-family header
        if len(data) < 4:
            return None, "truncated"
        return _parse_ipv4(data[4:]), "ip"
    if linktype == 101:  # raw IP
        if not data:
            return None, "truncated"
        version = data[0] >> 4
        if version == 4:
            return _parse_ipv4(data), "ip"
        if version == 6:
            return _parse_ipv6(data), "ip"
        return None, "non-ip"
    return None, "unsupported-linktype"


def analyse_pcap(path):
    """Read and analyse a pcap file (stdlib struct parsing, real).

    Returns protocol counts, top talkers, top destination ports,
    and a per-second timeline. A file that is not a pcap, or a
    record that is cut short, is reported as such — never guessed."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as e:
        return {"ok": False, "error": "could not read %s (%s)"
                % (path, e)}
    if size > MAX_PCAP_BYTES:
        return {"ok": False,
                "error": "file is %d bytes — over the %d MB limit "
                         "for analysis here" % (size, MAX_PCAP_BYTES // 1024 // 1024)}
    try:
        raw = path.read_bytes()
    except OSError as e:
        return {"ok": False, "error": "could not read %s (%s)"
                % (path, e)}
    if len(raw) < 24:
        return {"ok": False, "error": "file is too short to be a "
                "pcap file (needs a 24-byte global header)"}
    magic = raw[:4]
    if magic not in _PCAP_MAGICS:
        return {"ok": False,
                "error": "not a pcap file (unknown magic bytes %s)"
                         % magic.hex()}
    endian, ts_scale = _PCAP_MAGICS[magic]
    try:
        _ver_maj, _ver_min, _zone, _sig, _snaplen, linktype = \
            struct.unpack(endian + "HHIIII", raw[4:24])
    except struct.error:
        return {"ok": False, "error": "pcap global header is damaged"}
    if linktype not in _LINKTYPES:
        return {"ok": False,
                "error": "link type %d is not supported by this "
                         "parser (supported: %s)"
                         % (linktype, ", ".join(
                             "%d (%s)" % (k, v)
                             for k, v in sorted(_LINKTYPES.items())))}
    counts = {"tcp": 0, "udp": 0, "icmp": 0, "other-ip": 0,
              "arp": 0, "non-ip": 0, "truncated": 0}
    talkers = {}
    dst_ports = {}
    timeline = {}
    total_bytes = 0
    first_ts = last_ts = None
    offset = 24
    packets = 0
    truncated = 0
    while offset + 16 <= len(raw):
        ts_sec, ts_frac, incl_len, _orig_len = struct.unpack(
            endian + "IIII", raw[offset:offset + 16])
        offset += 16
        if incl_len > len(raw) - offset:
            truncated += 1
            counts["truncated"] += 1
            break
        data = raw[offset:offset + incl_len]
        offset += incl_len
        packets += 1
        total_bytes += incl_len
        ts = ts_sec + ts_frac * ts_scale
        if first_ts is None:
            first_ts = ts
        last_ts = ts
        bucket = int(ts_sec)
        timeline[bucket] = timeline.get(bucket, 0) + 1
        info, kind = _packet_from_link(linktype, data)
        if kind == "truncated":
            counts["truncated"] += 1
            continue
        if kind == "ip" and info is not None:
            counts[info["protocol"]] += 1
            talkers[info["src"]] = talkers.get(info["src"], 0) + 1
            if info["dst_port"] is not None:
                key = "%s/%d" % (info["protocol"], info["dst_port"])
                dst_ports[key] = dst_ports.get(key, 0) + 1
        else:
            counts[kind] += 1
    if offset < len(raw) and truncated == 0:
        # Trailing bytes too short for a record header.
        truncated += 1
        counts["truncated"] += 1
    duration = (last_ts - first_ts) if first_ts is not None else 0.0
    return {
        "ok": True, "file": str(path), "linktype": _LINKTYPES[linktype],
        "packets": packets, "bytes": total_bytes,
        "first_ts": first_ts, "last_ts": last_ts,
        "duration_seconds": round(duration, 6),
        "protocols": counts,
        "top_talkers": sorted(talkers.items(), key=lambda kv: -kv[1])[:10],
        "top_dst_ports": sorted(dst_ports.items(),
                                key=lambda kv: -kv[1])[:10],
        "timeline": {str(k): v for k, v in sorted(timeline.items())},
        "truncated_records": truncated,
    }


def format_pcap(rep):
    """Plain-text rendering of an analyse_pcap() report."""
    if not rep.get("ok"):
        return "Pcap analysis failed: %s\n" % rep.get("error", "?")
    lines = ["Pcap analysis — %s" % rep["file"],
             "Link type: %s" % rep["linktype"],
             "Packets: %d, bytes on the wire: %d"
             % (rep["packets"], rep["bytes"]),
             "Timespan: %.6f s" % rep["duration_seconds"]]
    lines.append("Protocols:")
    for name, count in rep["protocols"].items():
        lines.append("  %s: %d" % (name, count))
    lines.append("Top talkers (source address -> packets):")
    for addr, count in rep["top_talkers"] or [("(none)", 0)]:
        lines.append("  %s: %d" % (addr, count))
    lines.append("Top destination ports (protocol/port -> packets):")
    for port, count in rep["top_dst_ports"] or [("(none)", 0)]:
        lines.append("  %s: %d" % (port, count))
    lines.append("Timeline (second -> packets):")
    for sec, count in rep["timeline"].items():
        lines.append("  %s: %d" % (sec, count))
    if rep["truncated_records"]:
        lines.append("Note: %d record(s) were cut short and not counted "
                     "as full packets." % rep["truncated_records"])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- live capture

def _raw_socket_available():
    """Can this run open a raw packet socket (the privilege a live
    capture needs)? A probe only — no packets are read."""
    try:
        s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                          socket.ntohs(0x0003))
    except OSError:
        return False
    try:
        s.close()
    except OSError:
        pass
    return True


def _local_interface_names(sysfs_root="/sys/class/net"):
    try:
        return {p.name for p in Path(sysfs_root).iterdir()}
    except OSError:
        return set()


def live_capture(interface, count=100, confirm=False, run=None,
                 raw_probe=None, projects_dir=None):
    """Live capture — gated three ways, in order:

    1. confirm must be True (the owner's explicit confirmation in
       the command). Without it: refused, plainly.
    2. The interface must be a local interface on this machine.
    3. tcpdump must be installed AND a raw packet socket must be
       openable (the privilege). Without either: refused, plainly.

    Only then does tcpdump run, writing a pcap under projects/.
    The written file is analysed with analyse_pcap() and the
    summary is returned with it. Nothing is captured silently."""
    if not confirm:
        return {"ok": False, "refused": True,
                "reason": ("Live capture needs the owner's explicit "
                           "confirmation in the command (--confirm). "
                           "Without it, nothing is captured.")}
    if interface not in _local_interface_names():
        return {"ok": False, "refused": True,
                "reason": "%s is not an interface on this machine — "
                          "capture runs only on the owner's own "
                          "interfaces." % interface}
    if not shutil.which("tcpdump"):
        return {"ok": False, "refused": True,
                "reason": "tcpdump is not installed here, so no live "
                          "capture can run. Install tcpdump (free, "
                          "open) or analyse an existing pcap file "
                          "with `net pcap --file <file>` instead."}
    probe = raw_probe if raw_probe is not None else _raw_socket_available
    if not probe():
        return {"ok": False, "refused": True,
                "reason": ("this run cannot open a raw packet socket "
                           "(that privilege is needed to capture). "
                           "Run with the needed privileges, or analyse "
                           "an existing pcap file instead.")}
    if count < 1 or count > 100000:
        return {"ok": False, "error": "count must be 1–100000"}
    import datetime

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    outdir = Path(projects_dir) if projects_dir else PROJECTS_DIR
    outfile = outdir / ("capture-%s-%s.pcap" % (interface, stamp))
    try:
        outdir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": "could not make %s (%s)"
                % (outdir, e)}
    out = _run(["tcpdump", "-i", interface, "-c", str(count),
                "-w", str(outfile)], timeout=120, run=run)
    if not out["ok"] and not outfile.exists():
        return {"ok": False,
                "error": "tcpdump failed (%s)"
                         % (out["stderr"].strip() or "unknown error")}
    analysis = analyse_pcap(outfile)
    return {"ok": True, "file": str(outfile),
            "interface": interface, "count_requested": count,
            "analysis": analysis}


# ---------------------------------------------------------------------- subnet

def subnet_calc(cidr, netmask=None):
    """Subnet maths for one CIDR (or an address plus a netmask).
    Pure stdlib ipaddress — no live lookup, no guessing."""
    try:
        if netmask:
            net = ipaddress.ip_network("%s/%s" % (cidr, netmask),
                                       strict=False)
        else:
            net = ipaddress.ip_network(cidr, strict=False)
    except ValueError as e:
        return {"ok": False, "error": "not a valid network (%s)" % e}
    hosts = list(net.hosts())
    return {
        "ok": True, "input": cidr,
        "network": str(net.network_address),
        "broadcast": str(net.broadcast_address),
        "netmask": str(net.netmask),
        "wildcard": str(net.hostmask),
        "prefix_length": net.prefixlen,
        "total_addresses": net.num_addresses,
        "usable_hosts": len(hosts),
        "first_usable": str(hosts[0]) if hosts else None,
        "last_usable": str(hosts[-1]) if hosts else None,
        "version": net.version,
    }


def format_subnet(rep):
    if not rep.get("ok"):
        return "Subnet: %s\n" % rep.get("error", "?")
    lines = ["Subnet %s" % rep["input"],
             "  network: %s" % rep["network"],
             "  broadcast: %s" % rep["broadcast"],
             "  netmask: %s (/%d)" % (rep["netmask"],
                                      rep["prefix_length"]),
             "  wildcard: %s" % rep["wildcard"],
             "  total addresses: %d" % rep["total_addresses"],
             "  usable hosts: %d" % rep["usable_hosts"]]
    if rep["first_usable"]:
        lines.append("  first usable: %s" % rep["first_usable"])
        lines.append("  last usable: %s" % rep["last_usable"])
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------- protocol explainers

PROTOCOLS = {
    "tcp": ("TCP — Transmission Control Protocol. A reliable, ordered, "
            "connection-based way to move bytes between two programs. "
            "It numbers every piece, re-sends what gets lost, and "
            "delivers the pieces in order. Used by the web, mail, and "
            "file transfer — anywhere losing or scrambling data would "
            "break the job."),
    "udp": ("UDP — User Datagram Protocol. A light, connectionless way "
            "to send short messages with no delivery promise: fast, "
            "but a packet can be lost or arrive out of order and "
            "nobody re-sends it. Used by DNS lookups, live video and "
            "voice, and games — anywhere speed matters more than "
            "every packet arriving."),
    "icmp": ("ICMP — Internet Control Message Protocol. The network's "
             "error and status messages: 'that host is unreachable', "
             "'that packet was too big', and the echo request/reply "
             "that ping uses. It carries no user data — it reports "
             "on the network itself."),
    "dns": ("DNS — Domain Name System. Turns a name (like a website "
            "address) into an IP address by asking a resolver, which "
            "asks up the chain until an authoritative server answers. "
            "Without it, every address would have to be a number."),
    "http": ("HTTP — Hypertext Transfer Protocol. How a browser asks a "
             "server for a page and the server answers. Plain HTTP "
             "sends everything readable on the wire — use HTTPS "
             "instead whenever a login, a payment, or anything "
             "private is involved."),
    "https": ("HTTPS — HTTP over TLS. The same web requests as HTTP, "
              "wrapped in encryption so the content cannot be read or "
              "changed on the way. The padlock means the connection "
              "is encrypted and the server proved who it is."),
    "tls": ("TLS — Transport Layer Security. The encryption layer "
            "under HTTPS (and much else). The two ends agree on keys, "
            "check certificates, then encrypt everything that "
            "follows. The older name for it is SSL."),
    "dhcp": ("DHCP — Dynamic Host Configuration Protocol. How a device "
             "joining a network gets its address, netmask, gateway, "
             "and DNS server automatically, instead of someone typing "
             "them in by hand. The network's router usually hands "
             "these out."),
    "arp": ("ARP — Address Resolution Protocol. On a local network, "
            "turns an IP address into the hardware (MAC) address a "
            "frame must be sent to. It asks 'who has this address?' "
            "and the owner answers. IPv6 does the same job with "
            "Neighbour Discovery instead."),
    "ipv4": ("IPv4 — Internet Protocol version 4. The original address "
             "system: 32-bit addresses (four numbers, like "
             "192.168.1.1), about 4 billion of them, long since "
             "handed out. Packets carry a source and destination "
             "address; routers forward them hop by hop."),
    "ipv6": ("IPv6 — Internet Protocol version 6. The successor to "
             "IPv4: 128-bit addresses, so many that running out is "
             "not a practical concern. Devices can configure their "
             "own addresses, and NAT tricks are no longer needed."),
    "ethernet": ("Ethernet — the wired local-network standard. Data "
             "travels in frames between hardware (MAC) addresses over "
             "cables and switches. WiFi does the same job over radio; "
             "both carry IP packets on top."),
    "wifi": ("WiFi — wireless local networking (IEEE 802.11). Radios "
             "replace cables: a device joins a named network (SSID), "
             "usually with a password (WPA2/WPA3) that encrypts the "
             "airwaves. Same IP packets as Ethernet, different road."),
    "ssh": ("SSH — Secure Shell. An encrypted way to log in to and "
            "run commands on another machine, and to move files "
            "securely. Keys are the safer login; passwords over SSH "
            "are still encrypted, but far easier to guess."),
    "ip": ("IP — Internet Protocol. The addressing and forwarding "
          "layer every other internet protocol sits on. A packet "
          "carries a source and a destination address; each router "
          "passes it one hop closer to the destination."),
}


def explain_protocol(name):
    """Plain-language explainer for one protocol, from this module's
    own text — no live lookup, no guessing."""
    if not name:
        return {"ok": False, "error": "give a protocol name",
                "known": sorted(PROTOCOLS)}
    key = name.strip().lower()
    if key in PROTOCOLS:
        return {"ok": True, "protocol": key, "text": PROTOCOLS[key]}
    return {"ok": False, "error": "no explainer for %r" % name,
            "known": sorted(PROTOCOLS)}


def list_protocols():
    return sorted(PROTOCOLS)


# ------------------------------------------------------------------- reports

def save_report(name, text, projects_dir=None):
    """Save a plain-text analysis report under projects/ with a
    plain name, so the GUI can show it later. The name is kept
    inside projects/ — no path tricks, no overwrite of anything
    outside it. Returns the path, or an error dict."""
    clean = "".join(c for c in (name or "")
                    if c.isalnum() or c in ("-", "_")).strip("-_")
    if not clean:
        return {"ok": False, "error": "give a plain file name "
                "(letters, numbers, - and _ only)"}
    if not clean.endswith(".md"):
        clean += ".md"
    outdir = Path(projects_dir) if projects_dir else PROJECTS_DIR
    path = outdir / clean
    try:
        from tools import safe_io

        safe_io.atomic_write(path, text)
    except OSError as e:
        return {"ok": False, "error": "could not write %s (%s)"
                % (path, e)}
    return {"ok": True, "path": str(path)}
