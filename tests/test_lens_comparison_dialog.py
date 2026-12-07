#!/usr/bin/env python3
"""Lens comparison dialog (#785)."""

import csv
import os
import sys
import tempfile
import unittest
from unittest import mock

if os.environ.get("DISPLAY", "") == "" and sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    PYSIDE_AVAILABLE = True
except ImportError:  # pragma: no cover - environment guard
    QApplication = None  # type: ignore
    PYSIDE_AVAILABLE = False

from openlens.lens import Lens


@unittest.skipUnless(PYSIDE_AVAILABLE, "PySide6 is not installed")
class TestLensComparisonDialog(unittest.TestCase):
    def setUp(self):
        from openlens.gui.dialogs.lens_comparison import LensComparisonDialog

        self.app = QApplication.instance() or QApplication([])
        self.Dialog = LensComparisonDialog
        self.lenses = [
            Lens(
                name="A",
                radius_of_curvature_1=50.0,
                radius_of_curvature_2=-50.0,
                thickness=5.0,
                diameter=25.0,
                material="BK7",
            ),
            Lens(
                name="B",
                radius_of_curvature_1=100.0,
                radius_of_curvature_2=-100.0,
                thickness=3.0,
                diameter=30.0,
                material="SF11",
            ),
            Lens(
                name="C",
                radius_of_curvature_1=75.0,
                radius_of_curvature_2=-60.0,
                thickness=4.0,
                diameter=20.0,
                material="Fused Silica",
            ),
        ]

    def test_one_row_per_lens_and_expected_columns(self):
        dialog = self.Dialog(self.lenses)
        self.assertEqual(dialog._table.rowCount(), 3)
        headers = [
            dialog._table.horizontalHeaderItem(column).text()
            for column in range(dialog._table.columnCount())
        ]
        for expected in (
            "Focal Length (mm)",
            "Back Focal (mm)",
            "F-number",
            "Numerical Aperture",
            "RMS Spot (um)",
            "Spherical (mm)",
            "Edge Thickness (mm)",
            "Warnings",
        ):
            self.assertIn(expected, headers)
        self.assertTrue(dialog._table.item(0, 0).text())
        dialog.close()

    def test_missing_metric_is_shown_as_na(self):
        afocal = Lens(
            name="Afocal",
            radius_of_curvature_1=1e12,
            radius_of_curvature_2=1e12,
            thickness=5.0,
            diameter=25.0,
        )
        dialog = self.Dialog([afocal, self.lenses[0]])
        focal_column = 0
        self.assertEqual(dialog._table.item(0, focal_column).text(), "N/A")
        self.assertNotEqual(dialog._table.item(1, focal_column).text(), "N/A")
        dialog.close()

    def test_csv_export_writes_every_row(self):
        dialog = self.Dialog(self.lenses)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "comparison.csv")
            with mock.patch(
                "openlens.gui.dialogs.lens_comparison.QFileDialog.getSaveFileName",
                return_value=(path, ""),
            ), mock.patch("openlens.gui.dialogs.lens_comparison.QMessageBox.information"):
                dialog._on_export_csv()

            with open(path, newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        self.assertEqual([row["name"] for row in rows], ["A", "B", "C"])
        self.assertTrue(rows[0]["focal_length"])
        dialog.close()


if __name__ == "__main__":
    unittest.main()
