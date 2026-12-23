# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run python tests/Freecad/test_makera_time.py [path/to/makera_post.py] -v.

The stub supplies the already converted files. The real Makera post decides
whether and how to update each file's Studio TIME record.
"""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

POST = (Path(__file__).resolve().parents[2] / "CAM_Post_Processors" / "Freecad"
        / "26PostProcesssor_Machine" / "makera_post.py")
START = "G21 G90 G94\nG0 X0 Y0 Z0\n"


def program(body, seconds=999):
    time = "" if seconds is None else f";@MKR|TIME|seconds={seconds}\n"
    return (";@MKR|BEGIN\n" + time + ";@MKR|TOOLPATH|number=1|tool_number=1|name=Cut\n"
            ";@MKR|END\n;@MKR|TOOLPATH_START|toolpath_number=1\n" + body)


class ProcessorStub:
    def _convert_job_sections(self, postables):
        return postables


class StudioTimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        log = Obj(Level=Obj(INFO=1), setLevel=lambda *args: None, thisModule=lambda: "")
        modules = {
            "Path": Obj(Log=log, Command=object),
            "Path.Post.Processor": Obj(PostProcessor=ProcessorStub, SCOPE_JOB=1, SCOPE_MACHINE=2),
            "Path.Post.CAMErrors": Obj(CAMValueError=ValueError),
            "FreeCAD": Obj(Qt=Obj(translate=lambda _, s: s), Units=Obj(Quantity=float),
                           Console=Obj(PrintWarning=lambda msg: None)),
            "Machine.models.machine": Obj(OutputUnits=Obj(IMPERIAL="inch", METRIC="mm")),
        }
        with patch.dict(sys.modules, modules):
            cls.Makera = runpy.run_path(str(POST))["Makera"]

    def setUp(self):
        self.post = object.__new__(self.Makera)
        self.post._machine = Obj(postprocessor_properties={})
        self.post.values = dict(HEADER_TYPE="Studio", OUTPUT_HEADER=True,
                                MAKERA_MAX_FEEDRATE=1200.0, MAKERA_TIME_RAPID=1200.0)

    def check_file(self, original, expected):
        self.assertEqual(self.post._convert_job_sections([("cut", original)]), [("cut", expected)])

    def test_modal_moves_line_numbers_and_comments(self):
        # 30 mm rapid, 5 mm at 60 mm/min, then 3 mm at 120 mm/min.
        body = (START + "N10 G0 X30 (rough; G4)\nN20 G1 X33 Y4 F60 ; A180 (\n"
                "N30 G91\nN40 Z-3 F120\nM30")
        self.check_file(program(body), program(body, 8))

    def test_first_position_is_unknown_and_fractional_seconds_round_up(self):
        body = "G0 Z20\nG0 X100 Y100\nG1 Z17.8 F60\n"
        self.check_file(program(body), program(body, 3))

    def test_arcs_and_helix(self):
        # At 60 mm/min a unit-radius quarter circle takes pi/2 seconds.
        for move, seconds in [
            ("G3 X1 Y1 I0 J1", 2), ("G2 X1 Y1 I0 J1", 5),
            ("G2 X1 Y1 R1", 2), ("G3 X1 Y1 R-1", 5),
            ("G2 I1 J0", 7), ("G3 I1 J0 Z-5", 9),
            ("G18 G3 X1 Z1 I1 K0", 2), ("G19 G3 Y1 Z1 J0 K1", 2),
        ]:
            with self.subTest(move=move):
                body = START + move + " F60\n"
                self.check_file(program(body), program(body, seconds))

    def test_inches_and_independent_files(self):
        inch = "G20 G0 X0\nG0 X1\nG1 X2 F12\n"  # 1.27 s rapid plus 5 s feed
        metric = "G0 X100\nG1 X104 F60\n"
        files = [("one", program(inch)), ("two", program(metric))]
        self.assertEqual(self.post._convert_job_sections(files),
                         [("one", program(inch, 7)), ("two", program(metric, 4))])

    def test_insert_missing_record_and_preserve_crlf(self):
        body = START + "G1 Y2 F60"
        for previous in (None, 999):
            self.check_file(program(body, previous).replace("\n", "\r\n"),
                            program(body, 2).replace("\n", "\r\n"))

    def test_no_partial_estimate_on_unsupported_or_unknown_motion(self):
        for move in ("G1 A90", "G4", "G4 P-1", "M220 S50", "G1 X#1", "M98 P10", "G53 G0 X0",
                     "G93 G1 X3 F2", "G2 X15 Y2 I0 J0", "G55\nG1 X2 F60"):
            with self.subTest(move=move):
                original = program(START + "G1 X1 F60\n" + move + "\n")
                self.check_file(original, original)
        for body in ("G1 X2 F60", START + "G1 X2"):
            self.check_file(program(body), program(body))

    def test_seek_rate_and_cutting_feed_are_independent(self):
        # G0 F changes just this rapid. The next G0 uses the configured rate.
        # The G1 moves take 2 and 3 s. The two G0 moves take 2 and 1 s.
        body = START + "G1 X2 F60\nG0 X4 F60\nG0 X24\nG1 X27\n"
        self.check_file(program(body), program(body, 8))
        body = START + "G1 X1 F60\nG0 X6 F300\nG1 X9\n"
        self.check_file(program(body), program(body, 5))
        body = START + "G0 X2 F60\nG1 X3\n"
        self.check_file(program(body), program(body))

    def test_automatic_rate_and_override(self):
        body = START + "G0 X100\n"
        self.post.values["MAKERA_TIME_RAPID"] = 0
        for model, name, seconds in [("Z1", "Makera Z1", 5), ("Z1", "Makera_Z1_Pro", 3),
                                     ("CA1", "Carvera Air", 2), ("C1", "Carvera", 2)]:
            with self.subTest(model=model, name=name):
                self.post._machine.name = name
                self.post.values["MAKERA_MACHINE_ID"] = model
                self.check_file(program(body), program(body, seconds))
        self.post.values["MAKERA_TIME_RAPID"] = 600
        self.check_file(program(body), program(body, 10))
        self.assertEqual(self.post.values["MAKERA_MAX_FEEDRATE"], 1200.0)

    def test_dwell_uses_seconds_and_preserves_motion_mode(self):
        body = "G20 G0 X0\nG1 X1 F60\nG4 P2.5\nX2\nM30\nG1 X99\n"
        self.check_file(program(body), program(body, 5))

    def test_expanded_drilling_and_clearance(self):
        # Initial height is unknown. Two 5 mm plunges and two 10 mm rapids.
        body = "G0 Z5\nG1 Z0 F60\nG0 Z10\nG1 Z5\nG0 Z15\nG28\nM30\n"
        self.check_file(program(body), program(body, 11))

    def test_explicit_center_and_multiple_turns(self):
        body = START + "G0 X20\nG90.1 G3 I21 J0 P2 F60\n"
        self.check_file(program(body), program(body, 14))

    def test_header_without_toolpath_and_repeated_conversion(self):
        # Timing must also work if the post did not resolve any operation labels.
        original = ";@MKR|BEGIN\n;@MKR|END\n" + START + "G1 X6 F60\n"
        expected = original.replace(";@MKR|END", ";@MKR|TIME|seconds=6\n;@MKR|END")
        self.check_file(original, expected)
        self.check_file(expected, expected)
        self.check_file(original.replace(";@MKR|END", ""), original.replace(";@MKR|END", ""))

    def test_unsupported_section_does_not_block_a_supported_one(self):
        bad = program(START + "G1 X20 F60\nG81 Z-3 R1\n", None)
        good = START + "G1 X10 F60\n"
        self.assertEqual(self.post._convert_job_sections([("a", bad), ("b", program(good))]),
                         [("a", bad), ("b", program(good, 10))])

    def test_fractional_segments_round_once(self):
        body = START + "G91 G1 F60\n" + "X0.1\n" * 30
        self.check_file(program(body), program(body, 3))

    def test_bad_rapid_setting_does_not_break_export(self):
        original = program(START + "G0 X100\n")
        for value in (-1, float("nan"), float("inf"), "invalid"):
            with self.subTest(value=value):
                self.post.values["MAKERA_TIME_RAPID"] = value
                self.check_file(original, original)

    def test_cutting_feed_is_independent_of_rapid_setting(self):
        self.post.values["MAKERA_TIME_RAPID"] = 60.0
        body = START + "G1 X12 F360\nG0 X14\n"
        self.check_file(program(body), program(body, 4))

    def test_inch_header_and_machine_property_fallback(self):
        del self.post.values["MAKERA_TIME_RAPID"]
        self.post._machine.postprocessor_properties["makera_time_rapid"] = 1524.0
        body = "G0 X0\nG0 X1\nG1 X3 F60\n"
        header = ";@MKR|BEGIN\n;@MKR|UNIT|value=inch\n;@MKR|MAXFEEDRATE|value=4000\n"
        self.check_file(program(body).replace(";@MKR|BEGIN\n", header),
                        program(body, 3).replace(";@MKR|BEGIN\n", header))

    def test_no_studio_header(self):
        body = START + "G1 X10 F60\n"
        self.check_file(body, body)
        for style, enabled in (("Community", True), ("Studio", False)):
            self.post.values.update(HEADER_TYPE=style, OUTPUT_HEADER=enabled)
            self.check_file(program(body), program(body))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].endswith(".py"):
        POST = Path(sys.argv.pop(1))
    unittest.main()
