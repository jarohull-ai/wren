# Networking — Wren V4 tests and research

Date: 2026-11-08. Order: wired and wireless network tools.

## Research verdict (checked in this sandbox, 2026-11-08)

Standard system tooling, all free/open and offline:
- `ping`, `ip`, `dig`, `ss`, `arp`, `getent` — present. `ip` gives
  interfaces, link state, and routes for real. `dig`/`getent`
  resolve names for real.
- `iw`, `nmcli` — NOT installed here. WiFi scanning therefore
  cannot run in this sandbox, and `net scan` says so plainly.
  Both are free/open system tools; on a real wireless machine
  they install with the system package manager. No scan result
  is ever invented.
- `tcpdump`, `tshark`, `dumpcap`, `nmap` — NOT installed here.
  Live capture therefore cannot run in this sandbox, and it
  refuses plainly. Packet *reading* does not need them: pcap
  files are parsed with stdlib `struct` in `tools/network.py`.
- `scapy`, `dpkt`, `pyshark` — no Python packet libraries
  installed, and none are needed. No packet *crafting* is
  offered anywhere: nothing here builds packets to send at
  others.
- Raw sockets are blocked in this sandbox even as root: the
  system `ping` binary fails with `ping: socket: Operation not
  permitted`. That is a sandbox limit, not a code bug — the
  failure is reported with its real error, never replaced with
  invented numbers. TCP connect checks (port checks) work fine
  without raw sockets.
- This sandbox has no wireless interface at all
  (`/sys/class/net` holds only `lo` and a wired virtual
  interface; no `wireless` sysfs entry anywhere). WiFi scan
  is device-gated twice over here: no tool, no hardware.

What was left out, and why:
- Live capture on this machine: tcpdump absent + raw sockets
  blocked. The code path exists, is triple-gated, and is tested
  with the whole system layer faked — but it has NOT run live
  here. It needs a real machine with tcpdump and the privilege.
- WiFi scan live: no tool, no wireless hardware here. Parsing
  is tested against fake `iw` output; a real scan is unproven
  until a wireless machine runs it.
- `nmap`: not bundled. Port checks are plain TCP connects on
  allowed targets only, which is all this helper needs.

## What was built

`tools/network.py` (stdlib only, genderless language):
- Diagnostics from real system calls: `list_interfaces()`
  (wired/wireless/loopback via `ip`, sysfs fallback),
  `link_status()`, `routing_table()` (`ip route`, `/proc/net/route`
  fallback), `dns_lookup()` (stdlib `getaddrinfo`), `ping_host()`
  (system `ping`, summary parsed), `port_check()` (TCP connect,
  timed), `wifi_scan()` (`iw` then `nmcli`, plain message when
  absent), `diagnose()` (all of the above in one report).
- Pcap analysis: `analyse_pcap()` parses the pcap global header
  (little/big-endian, micro/nanosecond), Ethernet / Linux cooked /
  loopback / raw-IP link types, IPv4/IPv6, TCP/UDP/ICMP/ARP.
  Returns protocol counts, top talkers, top destination ports,
  per-second timeline, truncated-record count. Bad magic, short
  files, unsupported link types, and cut-short records are
  reported, never guessed.
- Live capture: `live_capture()` refuses unless (1) `--confirm`
  is given in the command, (2) the interface is local, (3)
  tcpdump is installed and a raw packet socket can be opened.
  Then tcpdump writes a pcap under `projects/` and the file is
  analysed. Nothing is captured silently.
- `subnet_calc()` (stdlib `ipaddress`): network, broadcast,
  netmask, wildcard, total/usable hosts, first/last usable.
- `explain_protocol()` / `list_protocols()`: plain-language
  explainers for 17 protocols, from this module's own text.
- `save_report()`: saves a report under `projects/` with a plain
  name; path tricks are stripped and the file stays inside
  `projects/`.

`main.py`: `net` commands — `status`, `diagnose`, `scan`, `pcap`,
`subnet`, `explain`, `capture`. `net status` only lists tool
presence (ungated, like `check-tools`). The rest need master on,
Private Mode off, the tools switch, and the network switch
(`self/switches.json` — set to `true` in this copy, since this
work was ordered). Ping and port checks run only against targets
in `self/ALLOWED_TARGETS.txt` (localhost by default); anything
else is refused in plain words, exactly like the security tools.

## Test suite

`tests/test_network.py` — 51 tests, all passing:

```
51 passed in ~72s
```

Coverage:
- Pcap on synthetic files built in the test (known packets in,
  known counts out): 3 TCP / 2 UDP / 1 ICMP / 1 ARP, top talkers
  10.0.0.1:4 and 10.0.0.3:2, ports tcp/80:3 and udp/53:2,
  timeline 1700000000:1, 1700000001:3, 1700000002:3. Also
  big-endian and nanosecond pcaps, bad magic, short file,
  missing file, truncated record, unsupported link type.
- Subnet maths: /24 (254 usable), /8, /31 (RFC 3021: both
  addresses usable), /32, netmask form, invalid input.
- Diagnostics with a fake `ip`/`ping` runner: interface kinds
  and addresses, sysfs fallback when `ip` is missing, routes
  from `ip` and from `/proc/net/route`, link state, DNS for
  localhost, ping summary parsing, ping failure reported with
  its real error, boundary refusals for an unauthorised target.
- WiFi scan: fake `iw` output parsed (2 networks, SSID, signal,
  security); no-tool and no-interface paths say so plainly.
- Live capture: refusal without `--confirm`, without tcpdump,
  without the raw-socket privilege, unknown interface; one
  success path with the whole system layer faked.
- Explainers, report saving (plain name, path-trick rejection).
- Real CLI in a copied tree: `net status`, `net subnet`,
  `net explain`, `net pcap`, capture refusal without `--confirm`,
  diagnose refusal for an unauthorised target, and the
  "Network switch is OFF" gate.

Full suite (baseline + new), run 2026-11-08 after the build:

```
313 passed, 1 skipped in 120.44s
```

The pre-existing suite was 262 passed, 1 skipped before this
work; the network tests add 51, and nothing regressed.

## Live proof (this sandbox, 2026-11-08)

Synthetic pcap, generated by the test builder and analysed by
the real CLI (`net pcap --file /tmp/sample-traffic.pcap`):
counts matched exactly — 7 packets, tcp 3, udp 2, icmp 1,
arp 1, top talkers 10.0.0.1:4 / 10.0.0.3:2, ports tcp/80:3 /
udp/53:2, timeline 1/3/3 over 2.000000 s. Report saved as
`projects/pcap-analysis-synthetic-sample.md` (labelled synthetic
in the name, so the GUI never mistakes it for real traffic).

Real diagnosis (`net diagnose`, target 127.0.0.1):
interfaces `lo` (loopback, 127.0.0.1/8, ::1/128) and `host0`
(wired, UP, 198.19.0.2/30) read from the real `ip` output;
routes `default via 198.19.0.1 dev host0` and `198.19.0.0/30`
read from the real routing table; DNS resolved; ports 80/443
on localhost measured closed (connection refused). Ping failed
honestly — raw sockets are blocked in this sandbox
(`Operation not permitted`) — and the report says exactly that.
Report saved as `projects/network-diagnosis-2026-11-08.md`.
The command exits 1 because the diagnosis is incomplete (ping
could not run here); the report is still saved.

Boundary proofs, live:
- `net capture --interface host0` (no `--confirm`): refused,
  "Live capture needs the owner's explicit confirmation in the
  command (--confirm). Without it, nothing is captured."
- `net diagnose --target 8.8.8.8`: ping and both port checks
  refused — "8.8.8.8 is not in self/ALLOWED_TARGETS.txt..."

## Device-gated / unproven here (honest gaps)

- Live WiFi scan: unproven. No `iw`/`nmcli`, no wireless
  hardware in this sandbox. Needs a real wireless machine.
- Live capture: unproven. No tcpdump, raw sockets blocked.
  Needs a real machine with tcpdump and the privilege.
- Live ping: unproven here for the same raw-socket reason.
  The parser is proven against real `ping` output format in
  tests; the binary itself runs on a normal machine.
- The sandbox DNS resolver answers every name (wildcard), so
  a "name does not exist" DNS failure could not be shown live;
  the bad-name path is tested with a syntactically invalid name
  instead.
- IPv6 pcap parsing is implemented but only exercised through
  the IPv4 synthetic files in tests; an IPv6 synthetic file is
  a gap to close if IPv6 capture analysis matters.

## Files

- Added: `tools/network.py`, `tests/test_network.py`,
  `TESTS_NETWORK_V4.md`
- Changed: `main.py` (`net` commands), `self/switches.json`
  (`network: true`), `README.md` (command list + feature list),
  `TOOLS.md` (networking inventory table)
- Reports: `projects/network-diagnosis-2026-11-08.md`,
  `projects/pcap-analysis-synthetic-sample.md`
- Not changed: `VERSION` in `main.py` (coordinator owns it),
  no zip packaged, nothing uploaded or shared.
