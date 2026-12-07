#!/usr/bin/env python3
"""Selection tab: library browsing and record actions (#818)."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

if os.environ.get("DISPLAY", "") == "" and sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    PYSIDE_AVAILABLE = True
except ImportError:  # pragma: no cover - environment guard
    QApplication = QMessageBox = Qt = None  # type: ignore
    PYSIDE_AVAILABLE = False

from openlens.lens import Lens
from openlens.optical_system import as_system


@unittest.skipUnless(PYSIDE_AVAILABLE, "PySide6 is not installed")
class TestSelectionTab(unittest.TestCase):
    def setUp(self):
        from openlens.__main__ import OpenLensWindow
        from openlens.gui.storage import LensStorage

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self.app = QApplication.instance() or QApplication([])
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage = LensStorage(self.temp_db)
        self.window = OpenLensWindow()
        self.window._storage = self.storage
        self.window._db_path = self.temp_db
        self.window._lenses = []
        self.window._assemblies = []
        self.window._current_lens = None
        self.window._current_assembly = None
        self.tab = self.window._selection_tab

    def tearDown(self):
        self.window.close()
        self.temp_dir.cleanup()
        for path in (self.temp_db, self.temp_db + "-shm", self.temp_db + "-wal"):
            if os.path.exists(path):
                os.remove(path)

    def _add_fixtures(self):
        self.lens = Lens(name="Alpha Lens")
        self.assembly = as_system(Lens(name="Element A"))
        self.assembly.name = "Beta Assembly"
        self.window._lenses = [self.lens]
        self.window._assemblies = [self.assembly]
        self.tab.refresh()

    def _row(self, kind, model):
        for row in range(self.tab._list_widget.count()):
            item = self.tab._list_widget.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == (kind, model.id):
                return item
        self.fail(f"{kind} {model.name!r} is not listed")

    def test_tab_is_wired_after_prescription(self):
        self.assertEqual(self.window._editor_tabs.count(), 8)
        self.assertEqual(self.window._editor_tabs.tabText(7), "Selection")
        self.assertIs(self.window._editor_tabs.widget(7), self.tab)

    def test_refresh_lists_lenses_and_assemblies(self):
        self._add_fixtures()
        self.assertEqual(self.tab._list_widget.count(), 2)
        self.assertIn("Alpha Lens", self.tab._list_widget.item(0).text())
        self.assertIn("Lens", self.tab._list_widget.item(0).text())
        self.assertIn("Beta Assembly", self.tab._list_widget.item(1).text())
        self.assertIn("Assembly", self.tab._list_widget.item(1).text())

    def test_filter_matches_name_and_kind(self):
        self._add_fixtures()
        self.tab._filter.setText("beta")
        self.assertEqual(self.tab._list_widget.count(), 1)
        self.assertIn("Beta Assembly", self.tab._list_widget.item(0).text())

        self.tab._filter.setText("assembly")
        self.assertEqual(self.tab._list_widget.count(), 1)
        self.assertIn("Beta Assembly", self.tab._list_widget.item(0).text())

    def test_load_selected_opens_the_matching_editor(self):
        self._add_fixtures()
        self.tab._list_widget.setCurrentItem(self._row("assembly", self.assembly))
        self.tab._on_load()

        self.assertIs(self.window._current_assembly, self.assembly)
        self.assertIsNone(self.window._current_lens)
        self.assertEqual(self.window._editor_tabs.currentIndex(), 1)

    def test_new_buttons_create_library_records(self):
        self._add_fixtures()
        before = len(self.window._lenses)
        self.tab._on_new_lens()
        self.assertEqual(len(self.window._lenses), before + 1)
        self.assertIs(self.window._current_lens, self.window._lenses[-1])

        before_assemblies = len(self.window._assemblies)
        self.tab._on_new_assembly()
        self.assertEqual(len(self.window._assemblies), before_assemblies + 1)
        self.assertIs(self.window._current_assembly, self.window._assemblies[-1])

    def test_new_from_preset_button_reaches_the_window_action(self):
        self._add_fixtures()
        with mock.patch.object(self.window, "_on_new_from_preset") as new_from_preset:
            self.tab._new_preset_btn.click()

        new_from_preset.assert_called_once_with()

    def test_duplicate_assembly_gets_fresh_identities(self):
        self._add_fixtures()
        self.tab._list_widget.setCurrentItem(self._row("assembly", self.assembly))
        self.tab._on_duplicate()

        self.assertEqual(len(self.window._assemblies), 2)
        copy = self.window._assemblies[-1]
        self.assertIs(self.window._current_assembly, copy)
        self.assertNotEqual(copy.id, self.assembly.id)
        self.assertIn("(copy)", copy.name)
        self.assertNotEqual(copy.elements[0].lens.id, self.assembly.elements[0].lens.id)

    def test_rename_selected_updates_library_and_editor(self):
        self._add_fixtures()
        self.window._set_current_item(self.lens)
        self.tab._list_widget.setCurrentItem(self._row("lens", self.lens))
        with mock.patch(
            "openlens.gui.tabs.selection_tab.QInputDialog.getText",
            return_value=("Renamed Lens", True),
        ):
            self.tab._on_rename()

        self.assertEqual(self.lens.name, "Renamed Lens")
        self.assertEqual(self.window._current_lens.name, "Renamed Lens")

    def test_delete_selected_confirms_and_removes(self):
        self._add_fixtures()
        other = Lens(name="Gamma Lens")
        self.window._lenses.append(other)
        self.tab.refresh()
        self.tab._list_widget.setCurrentItem(self._row("lens", self.lens))
        with mock.patch(
            "openlens.__main__.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.tab._on_delete()

        self.assertNotIn(self.lens, self.window._lenses)
        self.assertEqual(self.window._lenses, [other])

    def test_import_json_adds_an_independent_lens(self):
        path = os.path.join(self.temp_dir.name, "imported.json")
        source = Lens(name="Imported", radius_of_curvature_1=75.0)
        with open(path, "w") as handle:
            json.dump(source.to_dict(), handle)

        with mock.patch(
            "openlens.gui.tabs.selection_tab.QFileDialog.getOpenFileName",
            return_value=(path, ""),
        ):
            self.tab._on_import()

        self.assertEqual(len(self.window._lenses), 1)
        imported = self.window._lenses[0]
        self.assertEqual(imported.name, "Imported")
        self.assertNotEqual(imported.id, source.id)
        self.assertAlmostEqual(imported.radius_of_curvature_1, 75.0)

    def test_export_selected_writes_json(self):
        self._add_fixtures()
        path = os.path.join(self.temp_dir.name, "exported.json")
        self.tab._list_widget.setCurrentItem(self._row("lens", self.lens))
        with mock.patch(
            "openlens.__main__.QFileDialog.getSaveFileName",
            return_value=(path, ""),
        ):
            self.tab._on_export()

        with open(path) as handle:
            data = json.load(handle)
        self.assertEqual(data["name"], "Alpha Lens")

    def test_compare_opens_dialog_for_selected_lenses(self):
        self._add_fixtures()
        second = Lens(name="Gamma Lens")
        self.window._lenses.append(second)
        self.tab.refresh()
        self._row("lens", self.lens).setSelected(True)
        self._row("lens", second).setSelected(True)
        self.assertTrue(self.tab._compare_btn.isEnabled())

        captured = {}

        class FakeDialog:
            def __init__(self, lenses, parent):
                captured["lenses"] = lenses

            def exec(self):
                return 0

        with mock.patch("openlens.gui.dialogs.lens_comparison.LensComparisonDialog", FakeDialog):
            self.tab._on_compare()

        self.assertEqual([lens.name for lens in captured["lenses"]], ["Alpha Lens", "Gamma Lens"])

    def test_compare_is_disabled_with_fewer_than_two_lenses(self):
        self._add_fixtures()
        self._row("lens", self.lens).setSelected(True)
        self.assertFalse(self.tab._compare_btn.isEnabled())

    def test_batch_export_writes_one_file_per_selected_row(self):
        self._add_fixtures()
        self._row("lens", self.lens).setSelected(True)
        self._row("assembly", self.assembly).setSelected(True)
        self.assertEqual(len(self.tab._selected_items()), 2)

        with mock.patch(
            "openlens.gui.tabs.selection_tab.QInputDialog.getItem",
            return_value=("JSON", True),
        ), mock.patch(
            "openlens.gui.tabs.selection_tab.QFileDialog.getExistingDirectory",
            return_value=self.temp_dir.name,
        ), mock.patch(
            "openlens.gui.tabs.selection_tab.QMessageBox.information"
        ) as information:
            self.tab._on_batch_export()

        self.assertTrue(information.called)
        self.assertEqual(
            sorted(os.listdir(self.temp_dir.name)),
            ["Alpha_Lens.json", "Beta_Assembly.json"],
        )


if __name__ == "__main__":
    unittest.main()
