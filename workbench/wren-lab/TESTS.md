# Live tests — run 2026-11-03 in this sandbox (Python 3.12.3)

All commands below were actually run, not simulated. Expected
values are shown so Bunny can re-run them and compare.

## PASS — status / tool presence
- `python3 main.py status` → master=True, tools=True, security=True,
  network=False, private_mode=False, "brain loaded: NO — rule tools only"
- `python3 main.py check-tools` → every Kali top-10 tool, FreeCAD,
  OpenSCAD, KiCad, obabel: NOT INSTALLED HERE. python3/git present.
  This is the honest baseline: the starter does not claim those tools.

## PASS — physics
- projectile 20 m/s, 45°, from 0 m → range 40.7886 m, time 2.8842 s,
  max height 10.1972 m (no air drag, stated in output).
- pendulum 1.0 m → period 2.0064 s (small-angle approximation, stated).

## PASS — chemistry
- H2O → 18.015 g/mol; C6H12O6 → 180.156; Ca(OH)2 → 74.092
- Fe → 55.845; pH at [H+] = 1e-7 → 7.0

## PASS — engineering
- Ohm's law 12 V, 4 Ω → 3.0 A, 36.0 W
- Gear 12 → 36 teeth → ratio 3.0, output speed factor 0.3333
- OpenSCAD generator → wrote workbench/testbox.scad containing
  `cube([20.0, 20.0, 10.0]);` and said plainly it was NOT run as CAD.
  (Test file removed after the test; generator still works.)

## PASS — security gate
- `security check --target 127.0.0.1` → allowed, read-only socket
  probe, port 80 closed/unreachable (nothing exploited).
- `security check --target example.com` → REFUSED, with the
  authorized-work reason. No probe was sent.

## PASS — workbench gate
- `workbench sudo apt update` → refused (sudo not on allow-list).
- `workbench ls` → allowed, returncode 0, logged in runs/workbench.log.

## PASS — memory + switches
- `memory add` → fact persisted in self/memory.json and listed back.
- Private Mode ON → tool run blocked (exit 1) AND memory add
  blocked (exit 1), with the plain message. Switches restored
  afterwards; the "should NOT be written" fact was verified absent.
- Test fact added during testing was removed afterwards, so
  Bunny's copy starts clean (except the design facts in memory.json).

## NOT RUN / NOT CLAIMED
- RDKit, Open Babel, PySCF, pymatgen, ASE, FreeCAD, OpenSCAD,
  KiCad, ngspice, Gazebo/MuJoCo/PyBullet, any Kali tool, any
  local LLM brain, any robot-body design. All are SOURCE-VERIFIED
  in TOOLS.md only. Installing any of them is a future, explicit,
  logged step — never a claim made here.
- No Android build, no GUI, no voice, no cloud account. The
  starter is a Linux CLI. Those are later projects, if Bunny
  wants them.
