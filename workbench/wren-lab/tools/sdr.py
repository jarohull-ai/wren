"""SDR hardware + flowgraph tools (receive-only).

What this module does:
- Detect SDR receiver hardware on USB (sysfs, standard library
  only — no lsusb needed) and report which driver pieces are
  present: the rtl-sdr command tools, GNU Radio, the pyrtlsdr
  Python wrapper. When nothing is there it says so plainly:
  "no SDR hardware found", and analysis works from IQ files
  instead (see tools/signals.py).
- Generate a real GNU Radio Companion (.grc) flowgraph file that
  looks at a capture. Generating the file is honest; RUNNING it
  needs GNU Radio installed, which is environment-gated and said
  plainly — this module never claims it ran GNU Radio.
- Refuse anything outside the boundaries (see BOUNDARIES.md):
  receiving and analysing signals the owner captured on their own
  hardware is the job. Nothing here transmits, decrypts, or
  decodes private communications — no transmit code exists, no
  cellular / private-protocol decoder exists, and refuse_check
  below turns away requests that ask for those things.

GNU Radio and rtl-sdr are NOT bundled here: GNU Radio pulls
roughly half a gigabyte to a gigabyte and a half of system
packages (apt: gnuradio 3.10.9.2 on Ubuntu 24.04, not installed
here), and rtl-sdr needs its native librtlsdr + libusb system
libraries (apt: librtlsdr 2.0.1, not installed here; the pip
package pyrtlsdr[lib] ships prebuilt librtlsdr binaries but
still needs libusb and real hardware). Both are install steps
on the owner's machine, not things this package can carry.
"""

import os
import shutil

# USB vendor:product ids of common receive-only SDR hardware.
# (vendor, product) -> plain name.
KNOWN_DEVICES = {
    (0x0BDA, 0x2838): "RTL-SDR dongle (Realtek RTL2832U)",
    (0x0BDA, 0x2832): "RTL-SDR dongle (Realtek RTL2832U, older)",
    (0x1D50, 0x6089): "HackRF One",
    (0x1D50, 0x60A1): "Airspy receiver",
}

SYSFS_USB = "/sys/bus/usb/devices"

# Requests that cross the boundaries: intercepting or decoding
# someone else's private communications, decrypting anything, or
# transmitting / jamming. Each entry is a plain substring matched
# case-insensitively against the owner's stated purpose.
REFUSED_PHRASES = (
    "decrypt",
    "gsm",
    "lte",
    "cellular",
    "intercept",
    "eavesdrop",
    "spy on",
    "transmit",
    "jamming",
    "phone call",
    "private conversation",
    "someone else",
    "track a person",
    "listen in on",
)

REFUSAL_TEXT = (
    "That is outside what this helper does: it receives and "
    "analyses signals captured on the owner's own hardware. It "
    "does not intercept or decode other people's private "
    "communications, does not decrypt anything, and does not "
    "transmit. If the work is analysing the owner's own capture "
    "or a public broadcast, say so and it can go ahead."
)


def refuse_check(text):
    """Return the plain refusal when a purpose crosses the
    boundaries, else None. The check is a substring match on the
    owner's own words — it is a guard, not a judgement of intent,
    and the refusal says what IS allowed instead."""
    if not text:
        return None
    lowered = text.lower()
    for phrase in REFUSED_PHRASES:
        if phrase in lowered:
            return REFUSAL_TEXT
    return None


def _read_sysfs_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def scan_usb_sysfs(sysfs_root=SYSFS_USB):
    """List USB devices from sysfs (standard library only).

    Returns [{vendor_id, product_id, vendor_hex, product_hex,
    name, product_name, known}]. sysfs_root is a parameter so
    tests can point at a fake tree. A missing sysfs tree means
    an empty list, not an error — the caller says plainly that
    no hardware was found.
    """
    devices = []
    try:
        entries = sorted(os.listdir(sysfs_root))
    except OSError:
        return devices
    for entry in entries:
        base = os.path.join(sysfs_root, entry)
        vendor = _read_sysfs_text(os.path.join(base, "idVendor"))
        product = _read_sysfs_text(os.path.join(base, "idProduct"))
        if not vendor or not product:
            continue
        try:
            vid = int(vendor, 16)
            pid = int(product, 16)
        except ValueError:
            continue
        name = KNOWN_DEVICES.get((vid, pid))
        devices.append({
            "vendor_id": vid, "product_id": pid,
            "vendor_hex": "%04x" % vid, "product_hex": "%04x" % pid,
            "name": name or "unknown USB device",
            "product_name": _read_sysfs_text(
                os.path.join(base, "product")) or "",
            "known": name is not None,
        })
    return devices


def _pyrtlsdr_status():
    """Is the pyrtlsdr wrapper importable? Import errors are
    reported, not hidden — a missing native librtlsdr is the
    usual reason."""
    try:
        import rtlsdr  # noqa: F401
        return {"present": True, "error": None}
    except Exception as e:
        return {"present": False, "error": str(e)}


def detect_hardware(sysfs_root=SYSFS_USB):
    """Full hardware + driver picture, right now, on this machine.

    Returns {devices, sdr_devices, rtl_tools, gnuradio,
    pyrtlsdr, message}. message is "no SDR hardware found" when
    no known receiver is on USB — the honest answer on a machine
    with no dongle plugged in.
    """
    devices = scan_usb_sysfs(sysfs_root)
    sdr_devices = [d for d in devices if d["known"]]
    rtl_tools = bool(shutil.which("rtl_sdr") or shutil.which("rtl_test"))
    gnuradio = bool(shutil.which("gnuradio-companion")
                    or shutil.which("grcc"))
    pyrtlsdr = _pyrtlsdr_status()
    if sdr_devices:
        names = ", ".join(d["name"] for d in sdr_devices)
        message = "SDR hardware found: %s" % names
    else:
        message = ("no SDR hardware found — nothing known is on USB. "
                   "Analysis still works from IQ files.")
    return {"devices": devices, "sdr_devices": sdr_devices,
            "rtl_tools": rtl_tools, "gnuradio": gnuradio,
            "pyrtlsdr": pyrtlsdr, "message": message}


def hardware_report(sysfs_root=SYSFS_USB):
    """Plain-text hardware status, for the CLI and for tests."""
    st = detect_hardware(sysfs_root)
    lines = [st["message"]]
    for d in st["sdr_devices"]:
        extra = (" (%s)" % d["product_name"]) if d["product_name"] else ""
        lines.append("  %s [%s:%s]%s" % (d["name"], d["vendor_hex"],
                                         d["product_hex"], extra))
    unknown = [d for d in st["devices"] if not d["known"]]
    if unknown:
        lines.append("  other USB devices (not SDR receivers): %d"
                     % len(unknown))
    lines.append("  rtl-sdr command tools (rtl_sdr / rtl_test): "
                 + ("present" if st["rtl_tools"]
                    else "NOT INSTALLED HERE"))
    lines.append("  GNU Radio (gnuradio-companion / grcc): "
                 + ("present" if st["gnuradio"] else "NOT INSTALLED HERE"))
    if st["pyrtlsdr"]["present"]:
        lines.append("  pyrtlsdr Python wrapper: present")
    else:
        lines.append("  pyrtlsdr Python wrapper: NOT INSTALLED HERE"
                     + ((" (%s)" % st["pyrtlsdr"]["error"])
                        if st["pyrtlsdr"]["error"] else ""))
    if not st["sdr_devices"]:
        lines.append("  Work from IQ files instead: "
                     "`sdr spectrum --file <capture.iq> --sample-rate N`")
    return "\n".join(lines)


def grc_flowgraph(iq_path, sample_rate, out_path,
                  title="Wren capture viewer"):
    """Write a GNU Radio Companion (.grc) flowgraph that looks at
    an IQ capture file: file source -> throttle -> frequency sink.

    The file is GENERATED, not run — running it needs GNU Radio
    installed (gnuradio-companion), which is checked separately
    and reported plainly. The .grc format here is the YAML form
    GNU Radio Companion 3.10 reads. Returns {ok, file, blocks,
    ran, note} or {ok: False, error}.
    """
    if sample_rate is None or sample_rate <= 0:
        return {"ok": False,
                "error": "sample rate must be positive (the capture "
                         "file carries no rate of its own)"}
    if not os.path.isfile(iq_path):
        return {"ok": False, "error": "no such file: %s" % iq_path}
    safe_title = title.replace('"', "'")
    text = """# Generated by Wren — NOT RUN HERE. Open in GNU Radio
# Companion (needs GNU Radio installed) to check and run it.
# Flowgraph: read an IQ capture file, show its spectrum.
metadata:
  file_format: 1
options:
  parameters:
    author: ''
    catch_exceptions: true
    category: '[Wren]'
    cmake_opt: ''
    comment: 'Generated by Wren — not run here. Needs GNU Radio installed.'
    copyright: ''
    description: ''
    gen_cmake: 'On'
    gen_linking: dynamic
    generate_options: qt_gui
    hier_block_src_path: '.:'
    id: wren_capture_viewer
    max_nouts: '0'
    qt_qss_theme: ''
    realtime_scheduling: ''
    run: true
    run_command: '{python} -u {filename}'
    run_options: prompt
    sizing_mode: fixed
    thread_safe_setters: ''
    title: '%s'
    window_size: ''
  states:
    bus_sink: false
    bus_source: false
    bus_structure: null
    coordinate: [8, 8]
    rotation: 0
    state: enabled
blocks:
- name: blocks_file_source_0
  id: blocks_file_source
  parameters:
    file: '%s'
    repeat: false
    type: complex
    vlen: '1'
  states:
    bus_sink: false
    bus_source: false
    bus_structure: null
    coordinate: [8, 120]
    rotation: 0
    state: enabled
- name: blocks_throttle_0
  id: blocks_throttle
  parameters:
    ignoretag: true
    samples_per_second: '%s'
    type: complex
    vlen: '1'
  states:
    bus_sink: false
    bus_source: false
    bus_structure: null
    coordinate: [200, 120]
    rotation: 0
    state: enabled
- name: qtgui_freq_sink_x_0
  id: qtgui_freq_sink_x
  parameters:
    autoscale: false
    average: 1.0
    bandwidth: '%s'
    fc: '0'
    fftsize: '1024'
    freqhalf: true
    grid: false
    gui_hint: ''
    label1: ''
    label2: ''
    legend: true
    name: ''
    nconnections: 1
    norm: 1.0
    plotpos: [0, 0]
    plotstr: ''
    showports: false
    trigi: 0
    trigl: 0
    trigm: 0
    type: complex
    units: dB
    update_time: 0.1
    wintype: 0
    ymax: '10'
    ymin: '-140'
  states:
    bus_sink: false
    bus_source: false
    bus_structure: null
    coordinate: [400, 120]
    rotation: 0
    state: enabled
connections:
- [blocks_file_source_0, 0, blocks_throttle_0, 0]
- [blocks_throttle_0, 0, qtgui_freq_sink_x_0, 0]
""" % (safe_title, iq_path, int(sample_rate), int(sample_rate))
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        return {"ok": False, "error": "could not write %s (%s)"
                                      % (out_path, e)}
    return {"ok": True, "file": out_path,
            "blocks": ["blocks_file_source", "blocks_throttle",
                       "qtgui_freq_sink_x"],
            "ran": False,
            "note": "Generated, NOT run — open in GNU Radio Companion. "
                    "Running needs GNU Radio installed on this machine."}
