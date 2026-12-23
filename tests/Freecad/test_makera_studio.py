# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run the real Makera prefix code against small, synthetic FreeCAD postables.

From the repo root, run python tests/Freecad/test_makera_studio.py -v.
An optional first argument selects a different copy of makera_post.py.
"""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

POST = (Path(__file__).resolve().parents[2] / "CAM_Post_Processors" / "Freecad"
        / "26PostProcesssor_Machine" / "makera_post.py")


class ProcessorStub:
    def _build_header(self, postables):
        return Obj(Path=Obj(Commands=[]))

    def _collect_unit_command(self):
        return None

    def _make_postable(self, label, commands, data=None):
        return Obj(item_type="post", text=commands if isinstance(commands, str) else "")


def change(tc):
    return Obj(item_type="tool_controller", source=tc, data={"tool_number": tc.ToolNumber},
               text=f"T{tc.ToolNumber} M6\n")


def operation(name, tc, wrapped=False):
    source = Obj(Label=name, CycleTime="00:00:02")
    data = {}
    if wrapped:
        data["tool_controller"] = change(tc)
    else:
        source.ToolController = tc
    return Obj(item_type="operation", label=name, source=source, data=data, path=Obj(Commands=["G1 X1 F100"]),
               text=f"({name})\nG1 X1 F100\n")


def fields(program, kind, key):
    return [dict(x.split("=", 1) for x in line.split("|")[2:])[key]
            for line in program.splitlines() if line.startswith(f";@MKR|{kind}|")]


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        log = Obj(Level=Obj(INFO=1), setLevel=lambda *args: None, thisModule=lambda: "")
        modules = {
            "Path": Obj(Log=log, Command=object),
            "Path.Post.Processor": Obj(PostProcessor=ProcessorStub, SCOPE_JOB=1, SCOPE_MACHINE=2),
            "Path.Post.CAMErrors": Obj(CAMValueError=ValueError),
            "FreeCAD": Obj(Qt=Obj(translate=lambda _, s: s), Units=Obj(Quantity=float),
                           Console=Obj(PrintWarning=print)),
            "Machine.models.machine": Obj(OutputUnits=Obj(IMPERIAL="inch", METRIC="mm")),
        }
        stubs = patch.dict(sys.modules, modules)
        stubs.start()
        cls.addClassCleanup(stubs.stop)
        cls.Makera = runpy.run_path(str(POST))["Makera"]

    def setUp(self):
        self.a, self.b = [Obj(ToolNumber=n, Label=f"Tool {n}", Tool=None) for n in (1, 2)]
        self.post = object.__new__(self.Makera)
        self.post._machine = Obj(postprocessor_properties={})
        self.post._job = Obj(Tools=Obj(Group=[self.a, self.b]))
        self.post._operations = []
        self.post._stock_origin_data = lambda: None
        self.post.values = dict(HEADER_TYPE="Studio", OUTPUT_HEADER=True, OUTPUT_UNITS="mm",
                                AXIS_PRECISION=3, SAFETYBLOCK="", PREAMBLE="", PRE_JOB="")

    def expand(self, *sections):
        before = [[(id(item), item.text) for item in section] for section in sections]
        self.post._expand_prefix(list(enumerate(sections)))
        for section, expected in zip(sections, before):
            self.assertEqual([(id(i), i.text) for i in section if i.item_type != "post"], expected)
            self.assertTrue(all(not line or line.startswith((";", "("))
                                for i in section if i.item_type == "post"
                                for line in i.text.splitlines()))
        return ["".join(i.text for i in section) for section in sections]

    def test_wrapped_controller_and_return_to_first_tool(self):
        a, b = self.a, self.b
        program, = self.expand([change(a), operation("Pocket", a), change(b),
                                operation("Surface", b, wrapped=True), change(a),
                                operation("Finish", a)])
        self.assertEqual(fields(program, "TOOLPATH", "name"),
                         ["[T1]Pocket", "[T2]Surface", "[T1]Finish"])
        self.assertEqual(fields(program, "TOOLPATH", "tool_number"), ["1", "2", "1"])
        self.assertEqual(fields(program, "TOOLPATH_START", "toolpath_number"), ["1", "2", "3"])
        chunks = program.split(";@MKR|TOOLPATH_START|")[1:]
        self.assertEqual([[s for s in c.splitlines() if s.endswith(" M6")] for c in chunks],
                         [["T1 M6"], ["T2 M6"], ["T1 M6"]])

    def test_same_tool_without_another_change(self):
        a = self.a
        program, = self.expand([change(a), operation("Rough", a), operation("Trim", a, True)])
        self.assertEqual(fields(program, "TOOLPATH", "tool_number"), ["1", "1"])
        self.assertLess(program.index("(Rough)"), program.index("toolpath_number=2"))
        self.assertLess(program.index("toolpath_number=2"), program.index("(Trim)"))

    def test_each_file_has_its_own_tools_and_numbering(self):
        a, b = self.a, self.b
        programs = self.expand([change(a), operation("First", a)],
                               [change(b), operation("Second", b)])
        for program, tool in zip(programs, ["1", "2"]):
            self.assertEqual(fields(program, "TOOL", "number"), [tool])
            self.assertEqual(fields(program, "TOOLPATH", "tool_number"), [tool])
            self.assertEqual(fields(program, "TOOLPATH", "number"), ["1"])
            self.assertEqual(fields(program, "TOOLPATH_START", "toolpath_number"), ["1"])

    def test_missing_tool_change(self):
        with self.assertRaises(ValueError):
            self.expand([change(self.a), operation("Rough", self.a),
                         operation("Finish", self.b, wrapped=True)])

    def test_default_is_community(self):
        props = {p["name"]: p["default"] for p in self.Makera.get_property_schema()}
        self.assertEqual(props["header_type"], "Community")
        self.post.values["HEADER_TYPE"] = props["header_type"]
        program, = self.expand([change(self.a), operation("Pocket", self.a)])
        self.assertIn("(@FC|TOOL|number=1|", program)
        self.assertNotIn(";@MKR|", program)

    def test_fixture_between_change_and_operation(self):
        fixture = Obj(item_type="fixture", text="G54\n")
        op = operation("Edge", self.a, True)
        program, = self.expand([change(self.a), fixture, op, fixture, op])
        self.assertEqual(fields(program, "TOOLPATH", "number"), ["1", "2"])
        self.assertEqual(fields(program, "TOOL", "number"), ["1"])
        self.assertEqual(fields(program, "TIME", "seconds"), ["4"])
        self.assertLess(program.index("toolpath_number=1"), program.index("T1 M6"))
        self.assertEqual(program.count("T1 M6"), 1)

    def test_split_file_can_start_with_a_reused_controller(self):
        first, second = self.expand([change(self.a), operation("First", self.a)],
                                    [operation("Next", self.a, True)])
        for program in (first, second):
            self.assertEqual(fields(program, "TOOLPATH_START", "toolpath_number"), ["1"])
            self.assertEqual(fields(program, "TOOL", "number"), ["1"])
            self.assertEqual(fields(program, "TIME", "seconds"), ["2"])
        self.assertNotIn("M6", second)

    def test_no_fallback_to_unposted_job_operations(self):
        self.post._operations = [operation("Elsewhere", self.b).source]
        empty = operation("Empty", self.a)
        empty.path.Commands.clear()
        program, = self.expand([empty])
        self.assertNotIn(";@MKR|TOOLPATH", program)
        self.assertNotIn(";@MKR|TOOL|", program)

    def test_wrapper_number_must_match_source(self):
        op = operation("Trim", self.a, True)
        op.data["tool_controller"].data["tool_number"] = 2
        with self.assertRaises(ValueError):
            self.expand([change(self.a), op])

    def test_label_stays_on_one_comment_line(self):
        op = operation("Trim", self.a, True)
        op.label = "Edge|left\r\nG1 X999"
        program, = self.expand([change(self.a), op])
        self.assertEqual(fields(program, "TOOLPATH", "name"), ["[T1]Edge/left G1 X999"])
        self.assertNotIn("G1 X999", program.splitlines())

    def test_switches_do_not_enable_optional_output(self):
        self.post.values["LIST_TOOLS_IN_HEADER"] = False
        program, = self.expand([change(self.a), operation("Edge", self.a, True)])
        self.assertNotIn(";@MKR|TOOL|", program)
        self.assertEqual(fields(program, "TOOLPATH", "tool_number"), ["1"])
        self.post.values["OUTPUT_HEADER"] = False
        program, = self.expand([change(self.a), operation("Edge", self.a, True)])
        self.assertNotIn(";@MKR|", program)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].endswith(".py"):
        POST = Path(sys.argv.pop(1))
    unittest.main()
