"""Tests for tools/schematics.py (V4).

Stdlib unittest only. Invented examples only — never real personal
data. Genderless language throughout.

Live proofs live here too: generated files are parsed back (XML
parse for SVG, s-expression balance check for KiCad) rather than
just string-matched.
"""

import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import schematics as schem  # noqa: E402

CIRCUIT = "9V battery, 330 ohm resistor and a red LED"


class ParseTestCase(unittest.TestCase):
    def test_known_parts_in_description_order(self):
        comps = schem.parse_circuit(CIRCUIT)["components"]
        self.assertEqual([c["reference"] for c in comps],
                         ["BT1", "R1", "D1"])
        self.assertEqual(comps[0]["value"], "9V")
        self.assertEqual(comps[1]["value"], "330 ohm")
        self.assertEqual(comps[2]["value"], "red")

    def test_values_keep_their_units(self):
        comps = schem.parse_circuit(
            "5V battery and 100nF capacitor and 4.7k resistor")["components"]
        values = {c["reference"]: c["value"] for c in comps}
        self.assertEqual(values["BT1"], "5V")
        self.assertEqual(values["C1"], "100nF")
        self.assertEqual(values["R1"], "4.7k")

    def test_value_belongs_to_the_nearest_part_only(self):
        # "9V battery, switch" — the switch must NOT steal the 9V.
        comps = schem.parse_circuit(
            "9V battery, switch and a buzzer")["components"]
        values = {c["reference"]: c["value"] for c in comps}
        self.assertEqual(values["BT1"], "9V")
        self.assertEqual(values["SW1"], "push button")
        self.assertEqual(values["BZ1"], "5V")

    def test_counts(self):
        comps = schem.parse_circuit(
            "two 10k resistors and a red LED")["components"]
        self.assertEqual([c["reference"] for c in comps],
                         ["BT1", "R1", "R2", "D1"])
        comps = schem.parse_circuit("3 LEDs and a 9V battery")["components"]
        self.assertEqual([c["reference"] for c in comps],
                         ["R1", "D1", "D2", "D3", "BT1"])

    def test_led_without_resistor_gets_one_and_says_so(self):
        spec = schem.parse_circuit("red LED")
        refs = [c["reference"] for c in spec["components"]]
        self.assertIn("R1", refs)
        self.assertTrue(any("330 ohm" in n for n in spec["notes"]))

    def test_no_power_source_gets_a_battery_and_says_so(self):
        spec = schem.parse_circuit("10k resistor")
        self.assertEqual(spec["components"][0]["key"], "battery")
        self.assertTrue(any("9V battery" in n for n in spec["notes"]))

    def test_unknown_description_names_no_parts(self):
        spec = schem.parse_circuit("underwater basket weaving")
        self.assertEqual(spec["components"], [])
        self.assertEqual(spec["notes"], [])

    def test_module_note_says_pins_are_not_drawn(self):
        spec = schem.parse_circuit("arduino module and a red LED")
        self.assertTrue(any("NOT drawn" in n for n in spec["notes"]))

    def test_unknown_part_is_warned_not_dropped_silently(self):
        # 2026-11-09: "9V battery, 555 timer, speaker" drew a
        # battery wired straight to a speaker — the 555 vanished
        # from the drawing, the BOM, and the netlist, with no
        # warning anywhere. Warn-and-draw now: the rest is drawn,
        # and the missing part is said plainly.
        spec = schem.parse_circuit("9V battery, 555 timer, speaker")
        self.assertEqual([c["key"] for c in spec["components"]],
                         ["battery", "speaker"])
        self.assertTrue(any("do not know the 555 timer" in n
                            for n in spec["notes"]), spec["notes"])
        # The warning reaches the drawing, the BOM, and the
        # netlist — not just the result dict.
        self.assertIn("555 timer", schem.circuit_to_svg(spec))
        self.assertIn("do not know the 555 timer",
                      schem.bom_text(spec))
        self.assertIn("do not know the 555 timer",
                      schem.netlist_text(spec))
        # A bare part noun warns the same way.
        spec = schem.parse_circuit("9V battery, relay, red LED")
        self.assertTrue(any("do not know the relay" in n
                            for n in spec["notes"]), spec["notes"])

    def test_values_and_counts_are_not_unknown_parts(self):
        # "10k", "9V" and "two" are a value, a value, and a
        # count — none of them is an unknown part, so no warning.
        spec = schem.parse_circuit(
            "two 10k resistors and a red LED and a 9V battery")
        self.assertEqual(spec["notes"], [])


class KicadTestCase(unittest.TestCase):
    def setUp(self):
        self.spec = schem.parse_circuit(CIRCUIT)
        self.text = schem.circuit_to_kicad(self.spec)

    def test_required_headers(self):
        for token in ("(kicad_sch", "(version 20250114)",
                      '(generator "wren-schematics")',
                      "(generator_version", "(paper ", "(lib_symbols",
                      "(sheet_instances"):
            self.assertIn(token, self.text, token)
        # Third-party generator, never KiCad's own id (per the KiCad docs).
        self.assertNotIn('(generator "eeschema")', self.text)

    def test_balanced_sexpressions(self):
        check = schem.check_kicad(self.text)
        self.assertTrue(check["ok"], check["problems"])
        self.assertTrue(check["balanced"])

    def test_unbalanced_text_is_caught(self):
        bad = schem.check_sexpr_balanced("(kicad_sch (version 20250114)")
        self.assertFalse(bad["balanced"])
        self.assertIn("unclosed", bad["error"])
        bad2 = schem.check_sexpr_balanced('(kicad_sch "a)b" ) )')
        self.assertFalse(bad2["balanced"])
        # A paren inside a string or a comment does not count.
        good = schem.check_sexpr_balanced('(a "x)y" ; comment ( here\n)')
        self.assertTrue(good["balanced"])

    def test_every_lib_id_used_has_a_definition(self):
        for comp in self.spec["components"]:
            self.assertIn('"%s"' % comp["lib_id"], self.text)

    def test_placed_symbols_carry_reference_value_footprint(self):
        for comp in self.spec["components"]:
            self.assertIn('(lib_id "%s")' % comp["lib_id"], self.text)
            self.assertIn('"%s"' % comp["reference"], self.text)
            self.assertIn('"%s"' % comp["value"], self.text)

    def test_wires_and_nets_present(self):
        self.assertIn("(wire", self.text)
        self.assertIn('"N1"', self.text)
        self.assertIn('"GND"', self.text)
        self.assertIn('"VCC"', self.text)

    def test_coordinates_on_the_1_27mm_grid(self):
        for m in re.finditer(r"\(xy ([0-9.]+) ([0-9.]+)\)", self.text):
            for coord in (float(m.group(1)), float(m.group(2))):
                nearest = round(coord / 1.27)
                self.assertAlmostEqual(coord, nearest * 1.27, places=2)

    def test_deterministic(self):
        again = schem.circuit_to_kicad(schem.parse_circuit(CIRCUIT))
        self.assertEqual(self.text, again)

    def test_check_kicad_catches_missing_headers(self):
        check = schem.check_kicad("(kicad_sch (version 20250114)")
        self.assertFalse(check["ok"])
        self.assertTrue(check["problems"])


class SvgTestCase(unittest.TestCase):
    def test_schematic_svg_parses_as_xml(self):
        text = schem.circuit_to_svg(schem.parse_circuit(CIRCUIT))
        root = ET.fromstring(text)
        self.assertEqual(root.tag,
                         "{http://www.w3.org/2000/svg}svg")
        rendered = "".join(el.text or "" for el in root.iter()
                           if el.tag.endswith("text"))
        for token in ("BT1", "R1", "D1", "330 ohm", "GND", "VCC"):
            self.assertIn(token, rendered, token)

    def test_wiring_svg_parses_as_xml(self):
        text = schem.wiring_to_svg(schem.parse_circuit(CIRCUIT))
        root = ET.fromstring(text)
        self.assertEqual(root.tag,
                         "{http://www.w3.org/2000/svg}svg")


class BlueprintTestCase(unittest.TestCase):
    def test_dimensions_parsed_mm_cm_m(self):
        spec = schem.parse_blueprint("wooden box 200mm x 120mm x 80mm")
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]), (200.0, 120.0, 80.0))
        self.assertFalse(spec["defaulted"])
        spec = schem.parse_blueprint("steel plate 20cm x 10cm")
        self.assertEqual((spec["width_mm"], spec["depth_mm"]),
                         (200.0, 100.0))
        self.assertEqual(spec["material"], "steel")

    def test_dimensions_parsed_metres_meters(self):
        spec = schem.parse_blueprint("frame 4 metres by 5 metres, "
                                     "raised 1 metre")
        self.assertEqual((spec["width_mm"], spec["depth_mm"]),
                         (4000.0, 5000.0))
        self.assertFalse(spec["defaulted"])
        spec = schem.parse_blueprint("shelf 4 meters long, 2 meters deep")
        self.assertEqual((spec["width_mm"], spec["depth_mm"]),
                         (4000.0, 2000.0))
        spec = schem.parse_blueprint("stand 1 metre tall")
        self.assertEqual(spec["width_mm"], 1000.0)
        spec = schem.parse_blueprint("stand 1 meter tall")
        self.assertEqual(spec["width_mm"], 1000.0)
        spec = schem.parse_blueprint("frame 5 metres x 4 metres "
                                     "x 3.4 metres")
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]), (5000.0, 4000.0, 3400.0))
        self.assertFalse(spec["defaulted"])
        # Short units still work alongside the word spellings.
        spec = schem.parse_blueprint("table 4 m x 2 m")
        self.assertEqual((spec["width_mm"], spec["depth_mm"]),
                         (4000.0, 2000.0))
        spec = schem.parse_blueprint("plate 4000 mm x 2000 mm")
        self.assertEqual((spec["width_mm"], spec["depth_mm"]),
                         (4000.0, 2000.0))

    def test_unitless_numbers_share_the_trailing_unit(self):
        """Fix 2: numbers joined by x / by share one trailing unit.
        Regression: "5000 by 4000 mm" used to come out
        4000 x 60 x 40 — every number but the last was dropped,
        and the note then lied that no dimensions were given.
        """
        spec = schem.parse_blueprint("a small shed 5000 by 4000 mm")
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]), (5000.0, 4000.0, 40.0))
        self.assertEqual(spec["parsed_count"], 2)
        self.assertTrue(spec["defaulted"])
        spec = schem.parse_blueprint("a box 5 x 4 m")
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]), (5000.0, 4000.0, 40.0))
        spec = schem.parse_blueprint("a shelf 5000 x 4000 x 3400 mm")
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]),
                         (5000.0, 4000.0, 3400.0))
        self.assertEqual(spec["parsed_count"], 3)
        self.assertFalse(spec["defaulted"])
        # A repeated value is still three real dimensions.
        spec = schem.parse_blueprint("cube 500mm x 500mm x 500mm")
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]), (500.0, 500.0, 500.0))

    def test_dimension_note_names_what_was_given(self):
        """Fix 2: the note says which dimensions were given and
        which defaulted — never "no dimensions were given" when
        some were.
        """
        spec = schem.parse_blueprint("wooden box")
        self.assertEqual(spec["parsed_count"], 0)
        self.assertEqual(
            spec["dimension_note"],
            "No dimensions were given, so the default size "
            "100 x 60 x 40 mm was used.")
        spec = schem.parse_blueprint("a small shed 5000 by 4000 mm")
        self.assertEqual(
            spec["dimension_note"],
            "Only 2 of 3 dimensions were given "
            "(width 5000 mm, depth 4000 mm); "
            "height used the default (40 mm).")
        spec = schem.parse_blueprint("stand 1 metre tall")
        self.assertEqual(spec["parsed_count"], 1)
        self.assertEqual(
            spec["dimension_note"],
            "Only 1 of 3 dimensions was given "
            "(width 1000 mm); depth and height used the default "
            "(60 mm, 40 mm).")
        spec = schem.parse_blueprint("wooden box 200mm x 120mm x 80mm")
        self.assertEqual(spec["dimension_note"], "")
        # The note reaches the drawing, the materials list and
        # the result dict — in its honest form.
        text = schem.blueprint_to_svg(
            schem.parse_blueprint("a small shed 5000 by 4000 mm"))
        # The subtitle lowercases the note's first letter (it
        # follows a comma), the materials list keeps it as-is.
        self.assertIn("only 2 of 3 dimensions were given", text)
        self.assertNotIn("no dimensions were given", text.lower())
        mats = schem.blueprint_materials_text(
            schem.parse_blueprint("a small shed 5000 by 4000 mm"))
        self.assertIn("Only 2 of 3 dimensions were given", mats)

    def test_missing_dimensions_use_a_stated_default(self):
        spec = schem.parse_blueprint("wooden box")
        self.assertTrue(spec["defaulted"])
        self.assertEqual((spec["width_mm"], spec["depth_mm"],
                          spec["height_mm"]), (100.0, 60.0, 40.0))

    def test_blueprint_svg_parses_and_shows_dimensions(self):
        spec = schem.parse_blueprint("wooden box 200mm x 120mm x 80mm")
        text = schem.blueprint_to_svg(spec)
        root = ET.fromstring(text)
        rendered = " ".join(el.text or "" for el in root.iter()
                            if el.tag.endswith("text"))
        for token in ("FRONT", "TOP", "SIDE", "200 mm", "120 mm",
                      "80 mm"):
            self.assertIn(token, rendered, token)

    def test_default_size_is_stated_on_the_drawing(self):
        spec = schem.parse_blueprint("wooden box")
        text = schem.blueprint_to_svg(spec)
        self.assertIn("default size", text)
        self.assertIn("100 mm", text)

    def test_blueprint_views_do_not_overlap(self):
        """Layout: no view, label, dimension line or title block
        may land on top of another one, and everything must fit
        inside the page border. Regression: the old fixed layout
        put TOP on top of FRONT and the title block on top of
        SIDE's dimension line for any part taller than ~190 px.
        """
        def footprint(view):
            x, y, w, h = view
            # Label 28 px above, vertical dimension 18 px to the
            # left, bottom dimension 18 px below.
            return (x - 18.0, y - 28.0, x + w, y + h + 18.0)

        def overlaps(a, b):
            return not (a[2] <= b[0] or b[2] <= a[0]
                        or a[3] <= b[1] or b[3] <= a[1])

        cases = (
            "chicken coop for 6 hens, 2.4 metres wide, 1.8 metres "
            "deep, 2 metres tall, raised",
            "wooden box 200mm x 120mm x 80mm",
            "cube 500mm x 500mm x 500mm",
            "wooden box",
            "steel plate 20cm x 10cm",
        )
        for description in cases:
            spec = schem.parse_blueprint(description)
            width, height, front, top, side, block = (
                schem._blueprint_layout(spec))
            boxes = {
                "FRONT": footprint(front),
                "TOP": footprint(top),
                "SIDE": footprint(side),
                "title": block,
            }
            names = list(boxes)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    self.assertFalse(
                        overlaps(boxes[a], boxes[b]),
                        "%s overlaps %s for %r" % (a, b, description))
            for name, box in boxes.items():
                self.assertGreaterEqual(box[0], 8.0, (name, description))
                self.assertGreaterEqual(box[1], 8.0, (name, description))
                self.assertLessEqual(box[2], width - 8.0,
                                     (name, description))
                self.assertLessEqual(box[3], height - 8.0,
                                     (name, description))


class BomNetlistTestCase(unittest.TestCase):
    def setUp(self):
        self.spec = schem.parse_circuit(
            "two 10k resistors and a red LED and a 9V battery")

    def test_bom_text_groups_identical_parts(self):
        text = schem.bom_text(self.spec)
        self.assertIn("R1, R2", text)
        self.assertIn("Total parts: 4", text)
        self.assertIn("No live prices", text)

    def test_bom_csv_has_kicad_headers(self):
        lines = schem.bom_csv(self.spec).splitlines()
        self.assertEqual(lines[0],
                         "Reference,Qty,Value,Footprint,Datasheet,Description")
        self.assertTrue(any('"R1, R2",2,10k' in line for line in lines),
                        lines)

    def test_netlist_lists_every_net_and_pin(self):
        text = schem.netlist_text(self.spec)
        for net in ("NET VCC:", "NET N1:", "NET GND:"):
            self.assertIn(net, text, net)
        self.assertIn("BT1-+", text)
        self.assertIn("D1-K", text)


class GenerateFilesTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_generate_schematic_writes_five_real_files(self):
        r = schem.generate_schematic(CIRCUIT, out_dir=self.out)
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["brain_used"])
        self.assertEqual(len(r["files"]), 5)
        slug = schem.slugify(CIRCUIT)
        names = [Path(f).name for f in r["files"]]
        self.assertEqual(sorted(names), sorted([
            "%s.kicad_sch" % slug,
            "%s.svg" % slug,
            "%s_bom.txt" % slug,
            "%s_bom.csv" % slug,
            "%s_netlist.txt" % slug,
        ]))
        for f in r["files"]:
            self.assertTrue(Path(f).stat().st_size > 0, f)
        kicad = (self.out / names[0]).read_text()
        self.assertTrue(schem.check_kicad(kicad)["ok"])
        ET.parse(str(self.out / names[1]))

    def test_generate_schematic_unknown_writes_nothing(self):
        r = schem.generate_schematic("underwater basket weaving",
                                     out_dir=self.out)
        self.assertFalse(r["ok"])
        self.assertEqual(r["files"], [])
        self.assertIn("could not pick out any parts", r["error"])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_generate_blueprint_writes_svg_and_materials(self):
        r = schem.generate_blueprint("wooden box 200mm x 120mm x 80mm",
                                     out_dir=self.out)
        self.assertTrue(r["ok"])
        self.assertEqual(r["dimensions_mm"], [200.0, 120.0, 80.0])
        self.assertEqual(len(r["files"]), 2)
        ET.parse(r["files"][0])
        self.assertIn("200", Path(r["files"][1]).read_text())

    def test_generate_wiring_writes_svg_netlist_bom(self):
        r = schem.generate_wiring("9V battery, switch and a buzzer",
                                  out_dir=self.out)
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["files"]), 4)
        ET.parse(r["files"][0])
        self.assertIn("NET VCC:", Path(r["files"][1]).read_text())

    def test_slugify_is_file_safe(self):
        self.assertEqual(schem.slugify("My Box! (v2)"), "my_box_v2")
        self.assertEqual(schem.slugify(""), "drawing")


if __name__ == "__main__":
    unittest.main()
