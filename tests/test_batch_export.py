#!/usr/bin/env python3
"""Batch export of selected library items (#786)."""

import json
import os
import tempfile
import unittest

from openlens.gui.services.export_service import BATCH_FORMATS, ExportService
from openlens.lens import Lens


class _BrokenTarget:
    """A target whose serialization always fails."""

    name = "Broken"

    def to_dict(self):
        raise RuntimeError("nothing to serialize")


class TestBatchExport(unittest.TestCase):
    def setUp(self):
        self.service = ExportService(clock=lambda: None)
        self._tmp = tempfile.TemporaryDirectory()
        self.directory = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_two_records_with_the_same_name_get_separate_files(self):
        one = Lens(name="Same")
        two = Lens(name="Same")

        results = self.service.export_batch([one, two], self.directory, "json")

        self.assertEqual(len(results), 2)
        self.assertTrue(all(result.ok for _target, result in results))
        names = sorted(os.path.basename(result.path) for _target, result in results)
        self.assertEqual(names, ["Same-2.json", "Same.json"])

    def test_existing_file_is_not_overwritten(self):
        path = os.path.join(self.directory, "Same.json")
        with open(path, "w") as handle:
            handle.write("keep me")

        results = self.service.export_batch([Lens(name="Same")], self.directory, "json")

        self.assertEqual(os.path.basename(results[0][1].path), "Same-2.json")
        with open(path) as handle:
            self.assertEqual(handle.read(), "keep me")

    def test_unsafe_characters_are_replaced(self):
        results = self.service.export_batch([Lens(name="A/B: C")], self.directory, "json")

        self.assertEqual(os.path.basename(results[0][1].path), "A_B_C.json")

    def test_a_failure_does_not_stop_or_roll_back_the_rest(self):
        good = Lens(name="Good")
        broken = _BrokenTarget()

        results = self.service.export_batch([broken, good], self.directory, "json")

        self.assertEqual(len(results), 2)
        self.assertFalse(results[0][1].ok)
        self.assertIn("nothing to serialize", results[0][1].error)
        self.assertTrue(results[1][1].ok)
        with open(results[1][1].path) as handle:
            self.assertEqual(json.load(handle)["name"], "Good")

    def test_unknown_format_raises(self):
        with self.assertRaises(ValueError):
            self.service.export_batch([Lens()], self.directory, "unknown")

    def test_every_advertised_format_has_a_suffix(self):
        self.assertEqual(
            set(BATCH_FORMATS),
            {"stl", "step", "iso10110", "report", "json", "zemax"},
        )


if __name__ == "__main__":
    unittest.main()
