#!/usr/bin/env python3
"""Zemax import diagnostics carry source line context (#819, #824)."""

import os
import tempfile
import unittest

from openlens.export_formats import ZemaxSystemImporter


class TestZemaxImportDiagnostics(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".zmx")
        os.close(handle)

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def _import(self, text):
        with open(self.path, "w") as handle:
            handle.write(text)
        return ZemaxSystemImporter.import_system_with_warnings(self.path)

    def test_unknown_unit_reports_its_line(self):
        system, warnings = self._import("VERS 140000\nUNIT FURLONG\nMODE SEQ\n")
        self.assertEqual(system.elements, [])
        self.assertTrue(
            any("line 2" in message and "unit" in message.lower() for message in warnings),
            warnings,
        )

    def test_bad_field_value_reports_line_and_keyword(self):
        text = "\n".join(
            [
                "VERS 140000",  # 1
                "MODE SEQ",  # 2
                "SURF 1",  # 3
                "  TYPE STANDARD",  # 4
                "  CURV not-a-number",  # 5
                "  DISZ 5.0",  # 6
                "  DIAM 12.5",  # 7
                "  GLAS BK7",  # 8
                "SURF 2",  # 9
                "  CURV -0.02",  # 10
                "  DISZ 100.0",  # 11
                "  DIAM 12.5",  # 12
            ]
        )
        system, warnings = self._import(text)
        self.assertEqual(len(system.elements), 1)
        self.assertTrue(
            any("line 5" in message and "CURV" in message for message in warnings),
            warnings,
        )

    def test_dropped_element_reports_front_line(self):
        text = "\n".join(
            [
                "VERS 140000",
                "MODE SEQ",
                "SURF 1",  # 3
                "  TYPE STANDARD",
                "  CURV 0.02",
                "  DISZ -5.0",  # 6: negative thickness is invalid
                "  DIAM 25.0",
                "  GLAS BK7",
                "SURF 2",
                "  CURV -0.02",
                "  DISZ 100.0",
                "  DIAM 25.0",
            ]
        )
        system, warnings = self._import(text)
        self.assertEqual(system.elements, [])
        self.assertTrue(
            any("line 3" in message and "element 1 dropped" in message for message in warnings),
            warnings,
        )

    def test_unsupported_surface_reports_its_line(self):
        text = "\n".join(
            [
                "VERS 140000",
                "MODE SEQ",
                "SURF 0",
                "  TYPE STANDARD",
                "  CURV 0.0",
                "  DISZ INFINITY",
                "SURF 1",  # 7
                "  TYPE COORDBRK",
                "  DISZ 0.0",
            ]
        )
        _system, warnings = self._import(text)
        self.assertTrue(
            any(
                "line 7" in message and "unsupported surface type" in message
                for message in warnings
            ),
            warnings,
        )

    def test_bad_parm_reports_its_line(self):
        text = "\n".join(
            [
                "VERS 140000",
                "MODE SEQ",
                "SURF 1",
                "  TYPE EVENASPH",
                "  CURV 0.02",
                "  PARM two 1e-6",  # 6
                "  DISZ 5.0",
                "  DIAM 25.0",
                "  GLAS BK7",
                "SURF 2",
                "  CURV -0.02",
                "  DISZ 100.0",
                "  DIAM 25.0",
            ]
        )
        _system, warnings = self._import(text)
        self.assertTrue(
            any("line 6" in message and "PARM" in message for message in warnings),
            warnings,
        )


if __name__ == "__main__":
    unittest.main()
