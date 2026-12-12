"""Network tools tests (Wren V4 networking).

Covers, on temp files and a fake system layer only — the live
self/ and runs/ are never touched:
- pcap parsing on synthetic pcap files built here (known packets
  in, known counts out), little- and big-endian, bad magic,
  truncated records, missing file;
- subnet maths, including /31 and invalid input;
- diagnostics (interfaces, routes, links, DNS, ping, ports) with a
  fake `ip`/`ping` runner, plus boundary refusals for targets the
  owner has not authorised;
- WiFi scan: real tool absent here, so the fake layer proves the
  parsing and the plain "not available" path;
- live-capture refusal without confirmation, without tcpdump, and
  without the raw-socket privilege; and one success path with the
  whole system layer faked;
- protocol explainers and report saving (name kept inside
  projects/, no path tricks);
- real CLI in a copied tree, with the network switch on and off.

Genderless language throughout. Example addresses only.
"""

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SOURCE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE))

from tools import network as netmod

IGNORE = shutil.ignore_patterns(
    "models", "bin", "runs", "__pycache__", ".git",
    "phase7-scratch", "phase7-clean-test")


# ------------------------------------------------------------ synthetic pcap

def _ipv4(src, dst, proto, transport=b""):
    header = struct.pack(
        ">BBHHHBBH4s4s", 0x45, 0, 20 + len(transport), 1, 0x4000,
        64, proto, 0, socket.inet_aton(src), socket.inet_aton(dst))
    return header + transport


def _tcp(sport, dport):
    return struct.pack(">HHIIHHHH", sport, dport, 0, 0, 0x5000, 0, 0, 0)


def _udp(sport, dport):
    return struct.pack(">HHHH", sport, dport, 8, 0)


def _icmp():
    return struct.pack(">BBHI", 8, 0, 0, 0)


def _eth(payload, ethertype=0x0800):
    return (b"\x02\x00\x00\x00\x00\x01" + b"\x02\x00\x00\x00\x00\x02"
            + struct.pack(">H", ethertype) + payload)


def build_pcap(path, frames, endian="<", nano=False):
    """frames: list of (ts_sec, bytes). Writes a pcap file."""
    if endian == "<":
        magic = b"\xd4\xc3\xb2\xa1" if not nano else b"\x4d\x3c\xb2\xa1"
    else:
        magic = b"\xa1\xb2\xc3\xd4" if not nano else b"\xa1\xb2\x3c\x4d"
    out = [magic + struct.pack(endian + "HHIIII", 2, 4, 0, 0, 65535, 1)]
    for ts_sec, data in frames:
        out.append(struct.pack(endian + "IIII", ts_sec, 0,
                               len(data), len(data)))
        out.append(data)
    Path(path).write_bytes(b"".join(out))


def sample_frames():
    """Known traffic: 3 TCP (10.0.0.1 -> 10.0.0.2, dst port 80),
    2 UDP (10.0.0.3 -> 10.0.0.2, dst port 53), 1 ICMP, 1 ARP."""
    frames = []
    for i in range(3):
        frames.append((1700000000 + i,
                       _eth(_ipv4("10.0.0.1", "10.0.0.2", 6,
                                  _tcp(40000 + i, 80)))))
    for i in range(2):
        frames.append((1700000001,
                       _eth(_ipv4("10.0.0.3", "10.0.0.2", 17,
                                  _udp(50000 + i, 53)))))
    frames.append((1700000002,
                   _eth(_ipv4("10.0.0.1", "10.0.0.2", 1, _icmp()))))
    frames.append((1700000002, _eth(b"\x00" * 28, ethertype=0x0806)))
    return frames


# -------------------------------------------------------------- fake runner

FAKE_IP_ADDR = ("lo               UNKNOWN        127.0.0.1/8 ::1/128\n"
                "eth0             UP             192.168.1.10/24\n")
FAKE_IP_LINK = ("lo               UNKNOWN        00:00:00:00:00:00 "
                "<LOOPBACK,UP,LOWER_UP>\n"
                "eth0             UP             02:00:00:00:00:01 "
                "<BROADCAST,MULTICAST,UP,LOWER_UP>\n")
FAKE_IP_ROUTE = ("default via 192.168.1.1 dev eth0 proto dhcp\n"
                 "192.168.1.0/24 dev eth0 proto kernel scope link "
                 "src 192.168.1.10\n")
FAKE_PING = ("PING 127.0.0.1 (127.0.0.1) 56(84) bytes of data.\n"
             "64 bytes from 127.0.0.1: icmp_seq=1 ttl=64 time=0.05 ms\n"
             "\n--- 127.0.0.1 ping statistics ---\n"
             "4 packets transmitted, 4 received, 0% packet loss, "
             "time 3000ms\n"
             "rtt min/avg/max/mdev = 0.040/0.050/0.060/0.010 ms\n")
FAKE_IW_SCAN = ("BSS aa:bb:cc:dd:ee:01(on wlan0)\n"
                "        signal: -45.00 dBm\n"
                "        SSID: HomeNet\n"
                "        RSN:\n"
                "BSS aa:bb:cc:dd:ee:02(on wlan0)\n"
                "        signal: -70.00 dBm\n"
                "        SSID: CafeFree\n")


def fake_run_factory(outputs):
    """outputs: {(cmd tuple): (ok, stdout, stderr)}."""
    def fake_run(cmd, timeout=10):
        key = tuple(cmd)
        if key in outputs:
            ok, stdout, stderr = outputs[key]
            return {"ok": ok, "returncode": 0 if ok else 1,
                    "stdout": stdout, "stderr": stderr}
        return {"ok": False, "returncode": 127, "stdout": "",
                "stderr": "command not found here"}
    return fake_run


def run_cli(cwd, *args):
    r = subprocess.run(
        [sys.executable, "main.py", *args],
        cwd=str(cwd), capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


class PcapTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_known_packets_in_known_counts_out(self):
        p = self.dir / "sample.pcap"
        build_pcap(p, sample_frames())
        rep = netmod.analyse_pcap(p)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["packets"], 7)
        self.assertEqual(rep["protocols"]["tcp"], 3)
        self.assertEqual(rep["protocols"]["udp"], 2)
        self.assertEqual(rep["protocols"]["icmp"], 1)
        self.assertEqual(rep["protocols"]["arp"], 1)
        self.assertEqual(dict(rep["top_talkers"])["10.0.0.1"], 4)
        self.assertEqual(dict(rep["top_talkers"])["10.0.0.3"], 2)
        self.assertEqual(dict(rep["top_dst_ports"])["tcp/80"], 3)
        self.assertEqual(dict(rep["top_dst_ports"])["udp/53"], 2)
        self.assertEqual(rep["timeline"]["1700000000"], 1)
        self.assertEqual(rep["timeline"]["1700000001"], 3)
        self.assertEqual(rep["timeline"]["1700000002"], 3)
        self.assertEqual(rep["duration_seconds"], 2.0)
        self.assertEqual(rep["truncated_records"], 0)

    def test_big_endian_pcap_parses(self):
        p = self.dir / "be.pcap"
        build_pcap(p, sample_frames(), endian=">")
        rep = netmod.analyse_pcap(p)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["packets"], 7)
        self.assertEqual(rep["protocols"]["tcp"], 3)

    def test_nanosecond_pcap_parses(self):
        p = self.dir / "nano.pcap"
        build_pcap(p, sample_frames(), nano=True)
        rep = netmod.analyse_pcap(p)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["packets"], 7)

    def test_bad_magic_refused(self):
        p = self.dir / "not.pcap"
        p.write_bytes(b"NOPE" + b"\x00" * 40)
        rep = netmod.analyse_pcap(p)
        self.assertFalse(rep["ok"])
        self.assertIn("not a pcap", rep["error"])

    def test_too_short_file(self):
        p = self.dir / "short.pcap"
        p.write_bytes(b"\xd4\xc3\xb2\xa1\x00\x00")
        rep = netmod.analyse_pcap(p)
        self.assertFalse(rep["ok"])

    def test_missing_file(self):
        rep = netmod.analyse_pcap(self.dir / "nope.pcap")
        self.assertFalse(rep["ok"])
        self.assertIn("could not read", rep["error"])

    def test_truncated_record_counted_not_crashed(self):
        p = self.dir / "cut.pcap"
        build_pcap(p, sample_frames())
        raw = bytearray(p.read_bytes())
        # Corrupt the last record header: claim far more bytes
        # than the file holds.
        raw[-len(sample_frames()[-1][1]) - 16 + 8:
            -len(sample_frames()[-1][1]) - 16 + 12] = \
            struct.pack("<I", 999999)
        p.write_bytes(bytes(raw))
        rep = netmod.analyse_pcap(p)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["truncated_records"], 1)
        self.assertEqual(rep["packets"], 6)

    def test_unsupported_linktype(self):
        p = self.dir / "weird.pcap"
        build_pcap(p, sample_frames())
        raw = bytearray(p.read_bytes())
        raw[20:24] = struct.pack("<I", 999)  # linktype field
        p.write_bytes(bytes(raw))
        rep = netmod.analyse_pcap(p)
        self.assertFalse(rep["ok"])
        self.assertIn("link type 999", rep["error"])

    def test_format_roundtrip(self):
        p = self.dir / "sample.pcap"
        build_pcap(p, sample_frames())
        text = netmod.format_pcap(netmod.analyse_pcap(p))
        self.assertIn("Packets: 7", text)
        self.assertIn("tcp: 3", text)
        self.assertIn("10.0.0.1: 4", text)


class SubnetTestCase(unittest.TestCase):
    def test_slash24(self):
        r = netmod.subnet_calc("192.168.1.0/24")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["network"], "192.168.1.0")
        self.assertEqual(r["broadcast"], "192.168.1.255")
        self.assertEqual(r["netmask"], "255.255.255.0")
        self.assertEqual(r["wildcard"], "0.0.0.255")
        self.assertEqual(r["total_addresses"], 256)
        self.assertEqual(r["usable_hosts"], 254)
        self.assertEqual(r["first_usable"], "192.168.1.1")
        self.assertEqual(r["last_usable"], "192.168.1.254")

    def test_slash8_and_host_address_input(self):
        r = netmod.subnet_calc("10.20.30.40/8")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["network"], "10.0.0.0")
        self.assertEqual(r["usable_hosts"], 16777214)

    def test_slash31_point_to_point(self):
        # /31 (RFC 3021): both addresses are usable, no broadcast.
        r = netmod.subnet_calc("192.168.1.0/31")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["usable_hosts"], 2)
        self.assertEqual(r["first_usable"], "192.168.1.0")
        self.assertEqual(r["last_usable"], "192.168.1.1")

    def test_slash32_single_host(self):
        # /32: the one address is the host itself.
        r = netmod.subnet_calc("192.168.1.5/32")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["usable_hosts"], 1)
        self.assertEqual(r["first_usable"], "192.168.1.5")
        self.assertEqual(r["last_usable"], "192.168.1.5")

    def test_netmask_form(self):
        r = netmod.subnet_calc("192.168.1.10",
                               netmask="255.255.255.0")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["network"], "192.168.1.0")

    def test_invalid_input(self):
        r = netmod.subnet_calc("not-a-network")
        self.assertFalse(r["ok"])
        self.assertIn("not a valid network", r["error"])

    def test_format(self):
        text = netmod.format_subnet(netmod.subnet_calc("10.0.0.0/8"))
        self.assertIn("usable hosts: 16777214", text)


class DiagnosticsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        # Fake sysfs: eth0 wired, wlan0 wireless, lo loopback.
        self.sysfs = self.dir / "net"
        for name, wireless in (("lo", False), ("eth0", False),
                               ("wlan0", True)):
            d = self.sysfs / name
            d.mkdir(parents=True)
            (d / "operstate").write_text("up\n")
            (d / "address").write_text("02:00:00:00:00:01\n")
            if wireless:
                (d / "wireless").mkdir()
        self.run = fake_run_factory({
            ("ip", "-brief", "addr"): (True, FAKE_IP_ADDR, ""),
            ("ip", "-brief", "link"): (True, FAKE_IP_LINK, ""),
            ("ip", "route"): (True, FAKE_IP_ROUTE, ""),
            ("ping", "-c", "4", "-W", "2", "127.0.0.1"):
                (True, FAKE_PING, ""),
            ("iw", "dev", "wlan0", "scan"): (True, FAKE_IW_SCAN, ""),
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_interfaces_from_ip(self):
        rep = netmod.list_interfaces(run=self.run,
                                     sysfs_root=str(self.sysfs))
        self.assertTrue(rep["ok"], rep)
        by_name = {i["name"]: i for i in rep["interfaces"]}
        self.assertEqual(by_name["eth0"]["kind"], "wired")
        self.assertEqual(by_name["eth0"]["state"], "UP")
        self.assertEqual(by_name["eth0"]["addresses"],
                         ["192.168.1.10/24"])
        self.assertEqual(by_name["lo"]["kind"], "loopback")

    def test_list_interfaces_sysfs_fallback(self):
        def no_ip(cmd, timeout=10):
            return {"ok": False, "returncode": 127, "stdout": "",
                    "stderr": "command not found here"}
        rep = netmod.list_interfaces(run=no_ip,
                                     sysfs_root=str(self.sysfs))
        self.assertTrue(rep["ok"], rep)
        self.assertIn("ip tool missing", rep["source"])
        by_name = {i["name"]: i for i in rep["interfaces"]}
        self.assertEqual(by_name["wlan0"]["kind"], "wireless")
        self.assertEqual(by_name["wlan0"]["addresses"], [])

    def test_routing_table_from_ip(self):
        rep = netmod.routing_table(run=self.run)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["routes"][0]["destination"], "default")
        self.assertEqual(rep["routes"][0]["gateway"], "192.168.1.1")
        self.assertEqual(rep["routes"][0]["interface"], "eth0")

    def test_routing_table_proc_fallback(self):
        route_file = self.dir / "route"
        # /proc/net/route: Iface, Destination, Gateway, Flags,
        # RefCnt, Use, Metric, Mask — addresses little-endian hex.
        route_file.write_text(
            "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\t"
            "Mask\tMTU\tWindow\tIRTT\n"
            "eth0\t00000000\t0101A8C0\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
            "eth0\t0001A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n")

        def no_ip(cmd, timeout=10):
            return {"ok": False, "returncode": 127, "stdout": "",
                    "stderr": "command not found here"}
        rep = netmod.routing_table(run=no_ip, route_file=str(route_file))
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["routes"][0]["destination"], "default")
        self.assertEqual(rep["routes"][0]["gateway"], "192.168.1.1")
        self.assertEqual(rep["routes"][1]["destination"],
                         "192.168.1.0/24")

    def test_link_status(self):
        rep = netmod.link_status(run=self.run,
                                 sysfs_root=str(self.sysfs))
        self.assertTrue(rep["ok"], rep)
        by_name = {l["name"]: l for l in rep["links"]}
        self.assertTrue(by_name["eth0"]["up"])

    def test_dns_localhost(self):
        rep = netmod.dns_lookup("localhost")
        self.assertTrue(rep["ok"], rep)
        self.assertIn("127.0.0.1", rep["addresses"])

    def test_dns_bad_name(self):
        # A name with spaces is rejected before any resolver is
        # asked (this sandbox's resolver answers everything else,
        # so a plain unknown name would resolve here).
        rep = netmod.dns_lookup("not a host")
        self.assertFalse(rep["ok"])
        self.assertIn("could not resolve", rep["error"])

    def test_ping_parses_real_summary(self):
        rep = netmod.ping_host("127.0.0.1", run=self.run)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual((rep["sent"], rep["received"]), (4, 4))
        self.assertEqual(rep["loss_percent"], "0")
        self.assertEqual(rep["avg_ms"], 0.05)

    def test_ping_failure_reported_not_invented(self):
        def failing(cmd, timeout=10):
            return {"ok": False, "returncode": 1, "stdout": "",
                    "stderr": "ping: socket: Operation not permitted"}
        rep = netmod.ping_host("127.0.0.1", run=failing)
        self.assertFalse(rep["ok"])
        self.assertIn("Operation not permitted", rep["error"])

    def test_ping_refuses_unauthorised_target(self):
        rep = netmod.ping_host("8.8.8.8", run=self.run)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["refused"])
        self.assertIn("ALLOWED_TARGETS", rep["reason"])

    def test_port_check_refuses_unauthorised_target(self):
        rep = netmod.port_check("8.8.8.8", 80)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["refused"])

    def test_port_check_closed_is_a_real_result(self):
        # Port 1 on localhost: nothing listens there in practice.
        rep = netmod.port_check("127.0.0.1", 1, timeout=2)
        self.assertTrue(rep["ok"], rep)
        self.assertIn("closed/unreachable", rep["state"])

    def test_port_check_bad_port(self):
        rep = netmod.port_check("127.0.0.1", 70000)
        self.assertFalse(rep["ok"])

    def test_diagnose_combines_sections(self):
        rep = netmod.diagnose("127.0.0.1", run=self.run)
        self.assertTrue(rep["interfaces"]["ok"])
        self.assertTrue(rep["routes"]["ok"])
        self.assertTrue(rep["dns"]["ok"])
        self.assertTrue(rep["ping"]["ok"])
        self.assertTrue(rep["ok"])
        text = netmod.format_diagnose(rep)
        self.assertIn("192.168.1.10/24", text)
        self.assertIn("Ping: 4/4 replies", text)

    def test_wifi_scan_parses_iw(self):
        with mock.patch.object(netmod.shutil, "which",
                               side_effect=lambda t: t == "iw"):
            rep = netmod.wifi_scan(run=self.run,
                                   sysfs_root=str(self.sysfs))
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["tool"], "iw")
        self.assertEqual(len(rep["networks"]), 2)
        self.assertEqual(rep["networks"][0]["ssid"], "HomeNet")
        self.assertEqual(rep["networks"][0]["signal_dbm"], -45.0)
        self.assertEqual(rep["networks"][0]["security"], "RSN")
        self.assertEqual(rep["networks"][1]["ssid"], "CafeFree")

    def test_wifi_scan_no_tool_says_so_plainly(self):
        with mock.patch.object(netmod.shutil, "which",
                               return_value=False):
            rep = netmod.wifi_scan(run=self.run,
                                   sysfs_root=str(self.sysfs))
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["available"])
        self.assertIn("neither `iw` nor `nmcli`", rep["reason"])

    def test_wifi_scan_no_wireless_interface(self):
        plain = self.dir / "plain-net"
        d = plain / "eth0"
        d.mkdir(parents=True)
        rep = netmod.wifi_scan(run=self.run, sysfs_root=str(plain))
        self.assertFalse(rep["ok"])
        self.assertIn("no wireless interface", rep["reason"])


class CaptureTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.sysfs = self.dir / "net"
        (self.sysfs / "eth0").mkdir(parents=True)
        self.pcap = self.dir / "sample.pcap"
        build_pcap(self.pcap, sample_frames())

    def tearDown(self):
        self.tmp.cleanup()

    def test_refuses_without_confirmation(self):
        rep = netmod.live_capture("eth0", confirm=False)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["refused"])
        self.assertIn("--confirm", rep["reason"])

    def test_refuses_unknown_interface(self):
        rep = netmod.live_capture("no-such0", confirm=True)
        self.assertTrue(rep["refused"])
        self.assertIn("not an interface", rep["reason"])

    def test_refuses_without_tcpdump(self):
        with mock.patch.object(netmod.shutil, "which",
                               return_value=False), \
             mock.patch.object(netmod, "_local_interface_names",
                               return_value={"eth0"}):
            rep = netmod.live_capture("eth0", confirm=True)
        self.assertTrue(rep["refused"])
        self.assertIn("tcpdump is not installed", rep["reason"])

    def test_refuses_without_raw_socket_privilege(self):
        with mock.patch.object(netmod.shutil, "which",
                               side_effect=lambda t: t == "tcpdump"), \
             mock.patch.object(netmod, "_local_interface_names",
                               return_value={"eth0"}):
            rep = netmod.live_capture("eth0", confirm=True,
                                      raw_probe=lambda: False)
        self.assertTrue(rep["refused"])
        self.assertIn("raw packet socket", rep["reason"])

    def test_success_path_with_faked_system_layer(self):
        def fake_tcpdump(cmd, timeout=120):
            outfile = Path(cmd[cmd.index("-w") + 1])
            outfile.write_bytes(self.pcap.read_bytes())
            return {"ok": True, "returncode": 0, "stdout": "",
                    "stderr": ""}
        with mock.patch.object(netmod.shutil, "which",
                               side_effect=lambda t: t == "tcpdump"), \
             mock.patch.object(netmod, "_local_interface_names",
                               return_value={"eth0"}):
            rep = netmod.live_capture(
                "eth0", count=7, confirm=True, run=fake_tcpdump,
                raw_probe=lambda: True, projects_dir=self.dir)
        self.assertTrue(rep["ok"], rep)
        self.assertTrue(Path(rep["file"]).exists())
        self.assertEqual(rep["analysis"]["packets"], 7)
        self.assertEqual(rep["analysis"]["protocols"]["tcp"], 3)


class ExplainAndReportTestCase(unittest.TestCase):
    def test_explain_known_protocol(self):
        r = netmod.explain_protocol("TCP")
        self.assertTrue(r["ok"])
        self.assertIn("reliable", r["text"])

    def test_explain_unknown_lists_known(self):
        r = netmod.explain_protocol("made-up-proto")
        self.assertFalse(r["ok"])
        self.assertIn("tcp", r["known"])
        self.assertIn("dns", r["known"])

    def test_list_protocols(self):
        self.assertIn("ipv6", netmod.list_protocols())

    def test_save_report_plain_name(self):
        with tempfile.TemporaryDirectory() as d:
            r = netmod.save_report("my-diagnosis", "hello\n",
                                   projects_dir=d)
            self.assertTrue(r["ok"], r)
            self.assertEqual(Path(r["path"]).read_text(), "hello\n")
            self.assertTrue(str(r["path"]).endswith(".md"))

    def test_save_report_rejects_path_tricks(self):
        with tempfile.TemporaryDirectory() as d:
            r = netmod.save_report("../../escape", "x",
                                   projects_dir=d)
            self.assertTrue(r["ok"], r)
            self.assertEqual(Path(r["path"]).parent.resolve(),
                             Path(d).resolve())
            self.assertFalse(Path(d, "escape.md").exists() and
                             ".." in r["path"])

    def test_save_report_empty_name(self):
        with tempfile.TemporaryDirectory() as d:
            r = netmod.save_report("   ", "x", projects_dir=d)
            self.assertFalse(r["ok"])


class CliTestCase(unittest.TestCase):
    def _copy_tree(self, network_on):
        tmp = tempfile.mkdtemp()
        shutil.copytree(SOURCE, tmp, dirs_exist_ok=True,
                        ignore=IGNORE)
        switches = {"master": True, "network": network_on,
                    "security": True,
                    "tools": True}
        (Path(tmp) / "self" / "switches.json").write_text(
            json.dumps(switches))
        return tmp

    def test_net_status_lists_tools(self):
        cwd = self._copy_tree(network_on=False)
        try:
            rc, out = run_cli(cwd, "net", "status")
            self.assertEqual(rc, 0, out)
            self.assertIn("ping:", out)
            self.assertIn("tcpdump:", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_net_blocked_when_switch_off(self):
        cwd = self._copy_tree(network_on=False)
        try:
            rc, out = run_cli(cwd, "net", "diagnose")
            self.assertEqual(rc, 1, out)
            self.assertIn("Network switch is OFF", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_net_subnet_cli(self):
        cwd = self._copy_tree(network_on=True)
        try:
            rc, out = run_cli(cwd, "net", "subnet", "--cidr",
                              "192.168.1.0/24")
            self.assertEqual(rc, 0, out)
            self.assertIn("usable hosts: 254", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_net_explain_cli(self):
        cwd = self._copy_tree(network_on=True)
        try:
            rc, out = run_cli(cwd, "net", "explain", "--protocol",
                              "dns")
            self.assertEqual(rc, 0, out)
            self.assertIn("Domain Name System", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_net_pcap_cli(self):
        cwd = self._copy_tree(network_on=True)
        pcap = Path(cwd) / "sample.pcap"
        build_pcap(pcap, sample_frames())
        try:
            rc, out = run_cli(cwd, "net", "pcap", "--file",
                              str(pcap))
            self.assertEqual(rc, 0, out)
            self.assertIn("Packets: 7", out)
            self.assertIn("tcp: 3", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_net_capture_cli_refuses_without_confirm(self):
        cwd = self._copy_tree(network_on=True)
        try:
            rc, out = run_cli(cwd, "net", "capture", "--interface",
                              "eth0")
            self.assertEqual(rc, 1, out)
            self.assertIn("--confirm", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_net_diagnose_refuses_unauthorised_target(self):
        cwd = self._copy_tree(network_on=True)
        try:
            rc, out = run_cli(cwd, "net", "diagnose", "--target",
                              "8.8.8.8")
            self.assertEqual(rc, 1, out)
            self.assertIn("not in self/ALLOWED_TARGETS.txt", out)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
