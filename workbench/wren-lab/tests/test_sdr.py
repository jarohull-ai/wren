"""Tests for tools/sdr.py — hardware detection, boundary refusals,
GNU Radio flowgraph generation — plus CLI smoke tests for the
`sdr` / `signal` commands.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import sdr, signals

BASE = Path(__file__).resolve().parent.parent
FS = 48000


def _fake_sysfs(root, devices):
    """Build a fake /sys/bus/usb/devices tree.

    devices: list of (dirname, vendor_hex, product_hex, product_name)
    """
    for name, vendor, product, pname in devices:
        d = Path(root) / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "idVendor").write_text(vendor)
        (d / "idProduct").write_text(product)
        if pname:
            (d / "product").write_text(pname)


class SdrHardwareTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_fake_rtl_dongle_detected(self):
        root = str(self.dir / "usb")
        _fake_sysfs(root, [
            ("1-1", "0bda", "2838", "RTL-SDR Blog V3"),
            ("1-2", "1234", "5678", "Some Other Gadget"),
            ("usb1", "", "", ""),
        ])
        st = sdr.detect_hardware(sysfs_root=root)
        self.assertEqual(len(st["sdr_devices"]), 1)
        dev = st["sdr_devices"][0]
        self.assertEqual(dev["vendor_hex"], "0bda")
        self.assertEqual(dev["product_hex"], "2838")
        self.assertIn("RTL-SDR", dev["name"])
        self.assertIn("found", st["message"])
        self.assertEqual(len(st["devices"]), 2)

    def test_empty_sysfs_says_no_hardware_plainly(self):
        root = str(self.dir / "empty-usb")
        Path(root).mkdir(parents=True)
        st = sdr.detect_hardware(sysfs_root=root)
        self.assertEqual(st["sdr_devices"], [])
        self.assertTrue(st["message"].startswith("no SDR hardware found"),
                        st["message"])

    def test_missing_sysfs_tree_is_empty_not_an_error(self):
        st = sdr.detect_hardware(sysfs_root=str(self.dir / "no-such-dir"))
        self.assertEqual(st["devices"], [])
        self.assertTrue(st["message"].startswith("no SDR hardware found"))

    def test_real_machine_report_is_honest_either_way(self):
        # On this sandbox there is no dongle; on a machine with one
        # the report must say so. Either way it must not crash and
        # must name the driver pieces it checked.
        report = sdr.hardware_report()
        self.assertTrue("no SDR hardware found" in report
                        or "SDR hardware found" in report)
        self.assertIn("rtl-sdr command tools", report)
        self.assertIn("GNU Radio", report)
        self.assertIn("pyrtlsdr", report)

    def test_hardware_report_absent_message_names_iq_fallback(self):
        root = str(self.dir / "empty2")
        Path(root).mkdir(parents=True)
        report = sdr.hardware_report(sysfs_root=root)
        self.assertIn("no SDR hardware found", report)
        self.assertIn("IQ files", report)


class SdrRefusalTestCase(unittest.TestCase):
    def test_private_comms_refused(self):
        for text in (
                "decrypt the GSM call",
                "intercept a phone call",
                "eavesdrop on the neighbours",
                "spy on someone else",
                "transmit on 144 MHz",
                "track a person by their radio",
                "listen in on a private conversation",
                "decode LTE traffic",
        ):
            self.assertIsNotNone(sdr.refuse_check(text), text)

    def test_own_capture_allowed(self):
        for text in (
                "analyse my own FM broadcast capture",
                "look at the spectrum of a file I recorded",
                "demodulate an AM station I picked up",
                "",
                None,
        ):
            self.assertIsNone(sdr.refuse_check(text), text)

    def test_refusal_names_what_is_allowed(self):
        r = sdr.refuse_check("decrypt this")
        self.assertIn("own hardware", r)
        self.assertIn("does not", r)


class SdrGrcTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_grc_generated_not_run(self):
        iq = str(self.dir / "cap.iq")
        signals.synth_tone(iq, 5000.0, sample_rate=FS, duration_s=0.1)
        out = str(self.dir / "viewer.grc")
        r = sdr.grc_flowgraph(iq, FS, out)
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["ran"])
        self.assertIn("NOT run", r["note"])
        text = Path(out).read_text(encoding="utf-8")
        self.assertIn(iq, text)
        self.assertIn(str(FS), text)
        self.assertIn("blocks_file_source", text)
        self.assertIn("qtgui_freq_sink_x", text)
        self.assertIn("Generated by Wren", text)
        try:
            import yaml
        except Exception:
            self.skipTest("PyYAML not installed here — "
                          "substring checks above still ran")
        data = yaml.safe_load(text)
        self.assertEqual(data["metadata"]["file_format"], 1)
        self.assertIn("blocks", data)
        self.assertIn("connections", data)

    def test_grc_refuses_missing_file_and_bad_rate(self):
        out = str(self.dir / "x.grc")
        r = sdr.grc_flowgraph(str(self.dir / "nope.iq"), FS, out)
        self.assertFalse(r["ok"])
        iq = str(self.dir / "cap.iq")
        signals.synth_tone(iq, 5000.0, sample_rate=FS, duration_s=0.1)
        r = sdr.grc_flowgraph(iq, 0, out)
        self.assertFalse(r["ok"])


class SdrCliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.iq = str(self.dir / "tone.iq")
        signals.synth_tone(self.iq, 5000.0, sample_rate=FS,
                           duration_s=1.0)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, "main.py", *args],
            cwd=str(BASE), capture_output=True, text=True, timeout=120)

    def test_cli_hardware(self):
        r = self._run("sdr", "hardware")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SDR hardware", r.stdout)

    def test_cli_spectrum_finds_tone(self):
        r = self._run("sdr", "spectrum", "--file", self.iq,
                      "--sample-rate", str(FS))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("peak:", r.stdout)
        self.assertIn("500", r.stdout)
        self.assertIn("SNR:", r.stdout)
        self.assertIn("occupied bandwidth", r.stdout)

    def test_cli_signal_peaks(self):
        r = self._run("signal", "peaks", "--file", self.iq,
                      "--sample-rate", str(FS))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("peaks", r.stdout)

    def test_cli_spectrum_refuses_purpose(self):
        r = self._run("sdr", "spectrum", "--file", self.iq,
                      "--sample-rate", str(FS),
                      "--purpose", "decrypt a GSM call")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not", r.stdout)

    def test_cli_raw_without_rate_is_plain_error(self):
        r = self._run("sdr", "spectrum", "--file", self.iq)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sample rate", r.stdout.lower())


if __name__ == "__main__":
    unittest.main()
