# Tool & model inventory — verified, honestly labelled

Status key:
- **RUNS HERE** — imported / executed in this sandbox on 2026-11-03.
- **SOURCE-VERIFIED** — free + install route confirmed from the
  project's own pages / docs found by web search on 2026-11-03.
  NOT installed here; do not claim it ran.
- **NOT INSTALLED HERE** — checked with `which` / Python import
  on 2026-11-03 and absent. Install is a future, explicit step.

## Brain (the mind it thinks with — optional, honest slot)
| Tool / model | Status | Notes |
|---|---|---|
| llama.cpp | SOURCE-VERIFIED | MIT, free/open, GGUF runner, `llama-server` HTTP API. The engine Ollama builds on. |
| Ollama | SOURCE-VERIFIED + WIRED (Phase 7) | Free/open, local model server, OpenAI-compatible `:11434`. HTTP client in `tools/ollama.py`, backend for `brain generate --backend ollama` (explicit model name, or the single installed model). Localhost only, never auto-installed or auto-started. **No real Ollama run yet** — the client is proven against a local fake server only; `brain status` reports Ollama running/not running plainly. |
| Llama 3.2 1B / 3B Q4_K_M GGUF | SOURCE-VERIFIED | Open-weight, fits phone-class / small machines (1B ~0.8 GB, 3B ~2 GB class). |
| Llama 3.1 8B Q4_K_M GGUF | SOURCE-VERIFIED | ~4.9 GB, needs ~16 GB RAM or a GPU to breathe. |
| Dolphin uncensored GGUF family (1B/3B/8B) | SOURCE-VERIFIED, via Neuro Sentin wizard research | Uncensored brains only, per Bunny's standing rule for her AIs. Sizes: 1B 0.81 GB, 3B 2.02 GB, 8B 4.92 GB. NOT bundled here. |
| No brain loaded (starter default) | RUNS HERE | Starter says so plainly and uses rule tools. Not a fake LLM. |

## Chemistry
| Tool | Status | License / version found | What it is actually for |
|---|---|---|---|
| RDKit | SOURCE-VERIFIED, NOT INSTALLED HERE | BSD-3-Clause, release 2026.03.x (`pip install rdkit` or conda-forge) | Cheminformatics: SMILES/SMARTS, fingerprints, descriptors, conformers, reactions. The default open-source toolkit. |
| Open Babel | SOURCE-VERIFIED, NOT INSTALLED HERE | GPL-2.0, 3.2.1 (2026-07-11), `obabel` CLI, 110+ formats | File-format conversion, 3D generation, descriptors. Caveat found: round-tripping can silently change a molecule — use RDKit for serious work. |
| PySCF | SOURCE-VERIFIED, NOT INSTALLED HERE | Apache-2.0, 2.14.0 (2026-07-18), `pip install pyscf` | Quantum chemistry in Python: HF, DFT, MP2, CCSD(T), CASSCF. |
| Psi4 | SOURCE-VERIFIED, NOT INSTALLED HERE | LGPL-3, 1.11 (2026-06-30), conda-forge | Ab initio quantum chemistry, strong properties/NMR. Genuinely free, unlike ORCA (commercial/free mix — NOT used as a default). |
| Avogadro 2 | SOURCE-VERIFIED, NOT INSTALLED HERE | Free/open molecular editor | Viewing/editing molecules, symmetry-aware export. GUI, not a starter dependency. |
| Starter chemistry (this package) | RUNS HERE | stdlib only | Molar mass, element lookup, pH. No RDKit needed. No synthesis. |

## Physics / materials
| Tool | Status | Notes |
|---|---|---|
| numpy 1.26.4, scipy 1.11.4, sympy 1.12, matplotlib 3.6.3 | RUNS HERE | Imported and executed in this sandbox. The starter's physics engine. |
| ASE (Atomic Simulation Environment) | SOURCE-VERIFIED, NOT INSTALLED HERE | Python library for atomistic simulation: structure optimisation, MD, NEB, calculator interfaces to many codes. |
| pymatgen | SOURCE-VERIFIED, NOT INSTALLED HERE | MIT, 2026.5.4, `pip install pymatgen` | Materials analysis: structures, symmetry, phase/Pourbaix diagrams, diffraction, I/O for VASP/QE/ABINIT/CP2K/LAMMPS. Pin a version — its API moves. |
| Quantum ESPRESSO | SOURCE-VERIFIED, NOT INSTALLED HERE | GPL, open-source plane-wave DFT + pseudopotentials. Heavy, Fortran, MPI-capable. |
| LAMMPS | SOURCE-VERIFIED, NOT INSTALLED HERE | Open-source classical molecular dynamics (via the QUASAR stack: QE + MACE + LAMMPS + RASPA3, unified by ASE/pymatgen, all open-source). |
| Gazebo / MuJoCo / PyBullet | SOURCE-VERIFIED, NOT INSTALLED HERE | Open-source robot physics simulators. Gazebo is the standard open robot simulator; MuJoCo is fast/accurate for robot learning; PyBullet is Bullet Physics in Python. Install only for a robot project. |
| Starter physics (this package) | RUNS HERE | Projectile, energy, pendulum, ideal gas, beam deflection — all tested, see TESTS.md. |

## Engineering
| Tool | Status | License / notes |
|---|---|---|
| FreeCAD | SOURCE-VERIFIED, NOT INSTALLED HERE | LGPL-2.1-or-later, parametric 3D CAD, FEM/BIM, STEP/IGES/STL export, Python API. |
| OpenSCAD | SOURCE-VERIFIED, NOT INSTALLED HERE | GPL, programmatic/code-driven 3D CAD. Best when the design is a script, not clicks. |
| KiCad | SOURCE-VERIFIED, NOT INSTALLED HERE | GPL, schematic + PCB layout, DRC, BOM. The open EDA standard. |
| ngspice | SOURCE-VERIFIED, NOT INSTALLED HERE | Open circuit simulator, pairs with KiCad. |
| Blender | SOURCE-VERIFIED, NOT INSTALLED HERE | Open, art/animation/rendering — NOT engineering CAD (no parametric constraints, no manufacturing-ready output). Listed only so it is not mistaken for CAD. |
| Starter engineering (this package) | RUNS HERE | Ohm's law, power, gear ratio, resistors, beam deflection, plus OpenSCAD/FreeCAD/KiCad *script generators* (writes files; does not run CAD). |

## Security / pentesting — authorized work only (see BOUNDARIES.md)
| Tool | Status | What it is actually for |
|---|---|---|
| Kali Linux 2026.3 | SOURCE-VERIFIED, NOT INSTALLED HERE | Free/open Debian-based distribution from OffSec, hundreds of tools pre-loaded. Use as a VM, host-only lab network, verified image. |
| kali-tools-top10 | SOURCE-VERIFIED | aircrack-ng, burpsuite, hydra, john, metasploit-framework, netexec, nmap, responder, sqlmap, wireshark (+ zaproxy in some listings). |
| nmap | SOURCE-VERIFIED, NOT INSTALLED HERE | Host/port/service discovery. First tool on any engagement, lab-only here. |
| Wireshark | SOURCE-VERIFIED, NOT INSTALLED HERE | Packet capture/analysis, on own traffic only. |
| Burp Suite Community / ZAP | SOURCE-VERIFIED | Web-app testing (Community is free; Professional is paid — NOT required, NOT used as a default). |
| Metasploit Framework | SOURCE-VERIFIED, NOT INSTALLED HERE | Free exploit framework (separate from paid Metasploit Pro). Validates known flaws in a lab, nothing else, in this design. |
| Hydra / John the Ripper / Hashcat | SOURCE-VERIFIED | Password auditing on own hashes/accounts only. |
| sqlmap / Nikto / gobuster | SOURCE-VERIFIED | Web testing on own/lab apps only. |
| Starter security (this package) | RUNS HERE | Tool-presence check (`shutil.which`) + localhost-only socket probe + hard refusal for any other target. No exploit code. |

## Networking — free/open/offline tooling (Wren V4)
| Tool | Status | What it is actually for |
|---|---|---|
| `ip`, `ping`, `dig`, `ss`, `arp` | RUNS HERE | System diagnostics: interfaces, routes, links, DNS, port checks. `ping` fails plainly in sandboxes that block raw sockets — that failure is reported, never faked. |
| `iw`, `nmcli` | NOT INSTALLED HERE | WiFi scan. `net scan` says so plainly and scans nothing when they are absent. Free/open; install with the system package manager when a real wireless machine needs scanning. |
| tcpdump / tshark / Wireshark | NOT INSTALLED HERE | Live capture (`tcpdump`) and deep packet analysis (Wireshark/tshark). Free/open. Live capture here needs tcpdump + `--confirm` + the raw-socket privilege; pcap *reading* needs none of them — it is stdlib struct parsing in `tools/network.py`. |
| scapy / dpkt / pyshark | NOT INSTALLED HERE | Python packet libraries. Not needed: pcap reading is stdlib here, and no packet *crafting* is offered (nothing here builds packets to send at others). |
| nmap | NOT INSTALLED HERE | Port/service discovery. Not bundled and not needed: `net diagnose` does plain TCP connect checks on allowed targets only. Lab-only use, if ever installed. |
| Starter networking (this package) | RUNS HERE | Diagnostics, WiFi scan where the tool exists, stdlib pcap analysis, subnet maths, protocol explainers, gated live capture. See TESTS_NETWORK_V4.md. |

## Deliberately EXCLUDED (not free, or not honest to claim)
- VASP (licensed, not free), Gaussian (commercial), ORCA as a default
  (commercial/free mix), OpenEye toolkits (free download, licence
  key required), Burp Suite Professional / Nessus Expert (paid),
  Fusion 360 / SolidWorks / AutoCAD (proprietary CAD).
  If Bunny ever wants one, that is a separate, explicit, paid
  decision — never a hidden default.
