"""
OpenLens PySide6 Selection Tab
Library browser for stored lenses and assemblies
"""

import json
import logging
import uuid
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .base_tab import BaseTab
from ...lens import Lens, json_safe_radii
from ...optical_system import OpticalSystem
from ...validation import reject_non_finite_numbers, reject_oversized_file

logger = logging.getLogger(__name__)

#: Menu labels for batch export, mapped to :data:`BATCH_FORMATS` keys.
BATCH_FORMAT_CHOICES = (
    ("STL", "stl"),
    ("STEP", "step"),
    ("ISO 10110 (SVG)", "iso10110"),
    ("Report", "report"),
    ("JSON", "json"),
    ("Zemax (.zmx)", "zemax"),
)


class SelectionTab(BaseTab):
    """Browse, load and manage the SQLite lens/assembly library."""

    def _setup_ui(self) -> None:
        """Build the filter, library list and record actions."""
        layout = QVBoxLayout(self)

        title = QLabel("Lens Library")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)

        self._filter = QLineEdit()
        self._filter.setPlaceholderText("Filter by name or type...")
        self._filter.textChanged.connect(self._populate)
        layout.addWidget(self._filter)

        self._list_widget = QListWidget()
        self._list_widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._list_widget.itemSelectionChanged.connect(self._update_buttons)
        self._list_widget.itemDoubleClicked.connect(lambda _item: self._on_load())
        layout.addWidget(self._list_widget)

        buttons = QHBoxLayout()
        self._load_btn = QPushButton("Load")
        self._load_btn.clicked.connect(self._on_load)
        buttons.addWidget(self._load_btn)

        self._new_lens_btn = QPushButton("New Lens")
        self._new_lens_btn.clicked.connect(self._on_new_lens)
        buttons.addWidget(self._new_lens_btn)

        self._new_assembly_btn = QPushButton("New Assembly")
        self._new_assembly_btn.clicked.connect(self._on_new_assembly)
        buttons.addWidget(self._new_assembly_btn)

        self._new_preset_btn = QPushButton("New from Preset...")
        self._new_preset_btn.clicked.connect(self._on_new_preset)
        buttons.addWidget(self._new_preset_btn)

        self._duplicate_btn = QPushButton("Duplicate")
        self._duplicate_btn.clicked.connect(self._on_duplicate)
        buttons.addWidget(self._duplicate_btn)

        self._rename_btn = QPushButton("Rename")
        self._rename_btn.clicked.connect(self._on_rename)
        buttons.addWidget(self._rename_btn)

        self._delete_btn = QPushButton("Delete")
        self._delete_btn.clicked.connect(self._on_delete)
        buttons.addWidget(self._delete_btn)

        self._save_btn = QPushButton("Save")
        self._save_btn.clicked.connect(self._on_save)
        buttons.addWidget(self._save_btn)

        self._import_btn = QPushButton("Import...")
        self._import_btn.clicked.connect(self._on_import)
        buttons.addWidget(self._import_btn)

        self._export_btn = QPushButton("Export...")
        self._export_btn.clicked.connect(self._on_export)
        buttons.addWidget(self._export_btn)

        self._batch_export_btn = QPushButton("Export Selected...")
        self._batch_export_btn.clicked.connect(self._on_batch_export)
        buttons.addWidget(self._batch_export_btn)

        self._compare_btn = QPushButton("Compare")
        self._compare_btn.clicked.connect(self._on_compare)
        buttons.addWidget(self._compare_btn)

        layout.addLayout(buttons)
        self._update_buttons()

    def refresh(self) -> None:
        """Reload the rows from the window's library."""
        self._populate()

    def on_show(self) -> None:
        """Refresh the rows whenever the tab becomes visible."""
        self.refresh()

    def _window(self) -> Any:
        """The owning main window.

        Typed loosely because tabs are also embedded in test doubles that
        expose only the window methods they exercise.
        """
        return self._parent

    def _library_items(self):
        """The window's lenses and assemblies as ``(kind, model)`` pairs."""
        window = self._window()
        lenses = list(getattr(window, "_lenses", []) or [])
        assemblies = list(getattr(window, "_assemblies", []) or [])
        return [("lens", lens) for lens in lenses] + [
            ("assembly", assembly) for assembly in assemblies
        ]

    def _populate(self) -> None:
        """Rebuild the list, preserving the selected record and filter."""
        key = self._selected_key()
        query = self._filter.text().strip().lower()

        self._list_widget.blockSignals(True)
        self._list_widget.clear()
        selected_item = None
        for kind, model in self._library_items():
            if query and query not in model.name.lower() and query not in kind:
                continue
            label = f"{model.name}  ({kind.title()})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, (kind, model.id))
            self._list_widget.addItem(item)
            if (kind, model.id) == key:
                selected_item = item
        if selected_item is not None:
            self._list_widget.setCurrentItem(selected_item)
        self._list_widget.blockSignals(False)
        self._update_buttons()

    def _selected_key(self):
        """The ``(kind, id)`` of the highlighted row, or None."""
        current = self._list_widget.currentItem()
        if current is None:
            return None
        return current.data(Qt.ItemDataRole.UserRole)

    def _selected_item(self):
        """The model behind the highlighted row, or None."""
        key = self._selected_key()
        if key is None:
            return None
        kind, item_id = key
        for candidate_kind, model in self._library_items():
            if candidate_kind == kind and model.id == item_id:
                return kind, model
        return None

    def _update_buttons(self) -> None:
        """Enable record actions only while a row is selected."""
        has_selection = self._selected_key() is not None
        for button in (
            self._load_btn,
            self._duplicate_btn,
            self._rename_btn,
            self._delete_btn,
            self._export_btn,
        ):
            button.setEnabled(has_selection)
        selected = self._selected_items()
        self._batch_export_btn.setEnabled(bool(selected))
        self._compare_btn.setEnabled(sum(1 for kind, _model in selected if kind == "lens") >= 2)

    def _selected_items(self):
        """The highlighted models as ``(kind, model)`` pairs, in list order."""
        by_key = {(kind, model.id): (kind, model) for kind, model in self._library_items()}
        selected = []
        for item in self._list_widget.selectedItems():
            key = item.data(Qt.ItemDataRole.UserRole)
            if key in by_key:
                selected.append(by_key[key])
        return selected

    def _status(self, message: str) -> None:
        """Report an action on the window's status bar."""
        window = self._window()
        if window is not None and hasattr(window, "_update_status"):
            window._update_status(message)

    def _on_load(self) -> None:
        """Load the highlighted record into the matching editor."""
        selected = self._selected_item()
        if selected is None:
            return
        kind, model = selected
        self._window()._set_current_item(model, is_assembly=kind == "assembly")

    def _on_new_lens(self) -> None:
        """Create a new standalone lens through the window action."""
        self._window()._on_new_lens()
        self.refresh()

    def _on_new_assembly(self) -> None:
        """Create a new assembly through the window action."""
        self._window()._on_new_assembly()
        self.refresh()

    def _on_new_preset(self) -> None:
        """Create an independent copy of a read-only stock preset."""
        self._window()._on_new_from_preset()
        self.refresh()

    def _on_duplicate(self) -> None:
        """Add an independent copy of the highlighted record."""
        selected = self._selected_item()
        if selected is None:
            return
        kind, model = selected
        window = self._window()
        if kind == "lens":
            window._set_current_item(model, is_assembly=False)
            window._on_duplicate_lens()
            self.refresh()
            return

        copy = window._library_service.duplicate_assembly(model)
        window._assemblies.append(copy)
        window._set_current_item(copy, is_assembly=True)
        window._save_to_database()
        self.refresh()
        self._status(f"Duplicated: {copy.name}")

    def _on_rename(self) -> None:
        """Rename the highlighted record and persist it."""
        selected = self._selected_item()
        if selected is None:
            return
        kind, model = selected
        name, accepted = QInputDialog.getText(
            self, f"Rename {kind.title()}", "Name:", text=model.name
        )
        name = name.strip()
        if not accepted or not name or name == model.name:
            return
        model.name = name
        window = self._window()
        if window._save_to_database():
            self._status(f"Renamed to: {name}")
        if window._current_lens is model:
            window._lens_editor.load_lens(model)
        elif window._current_assembly is model:
            window._assembly_tab_widget.load_system(model)
        self.refresh()

    def _on_delete(self) -> None:
        """Delete the highlighted record after the window's confirmation."""
        selected = self._selected_item()
        if selected is None:
            return
        kind, model = selected
        self._window()._set_current_item(model, is_assembly=kind == "assembly")
        self._window()._confirm_and_delete_lens()
        self.refresh()

    def _on_save(self) -> None:
        """Commit pending edits and save the library snapshot."""
        self._window()._on_save()
        self.refresh()

    @staticmethod
    def _fresh_ids(system: OpticalSystem) -> None:
        """Give a loaded system and its element lenses new identities."""
        system.id = uuid.uuid4().hex
        for element in system.elements:
            element.lens.id = uuid.uuid4().hex
            element.lens_id = element.lens.id

    def _on_import(self) -> None:
        """Import a lens or assembly from a JSON interchange file."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Import JSON", "", "JSON Files (*.json);;All Files (*)"
        )
        if not path:
            return

        try:
            reject_oversized_file(path)
            with open(path, "r") as handle:
                data = json.load(handle)
            data = json_safe_radii(data)
            reject_non_finite_numbers(data, "imported file")
            model: Any
            if isinstance(data, dict) and data.get("type") == "OpticalSystem":
                model = OpticalSystem.from_dict(data)
                self._fresh_ids(model)
            else:
                model = Lens.from_dict(data)
                model.id = uuid.uuid4().hex
        except Exception as e:
            logger.error("JSON import failed: %s", e)
            QMessageBox.critical(self, "Import failed", f"Could not import '{path}':\n\n{e}")
            return

        self._window()._load_lens_from_data(model)
        self._window()._save_to_database()
        self.refresh()
        self._status(f"Imported: {model.name}")

    def _on_export(self) -> None:
        """Export the highlighted record through the window's Save As action."""
        selected = self._selected_item()
        if selected is None:
            return
        kind, model = selected
        self._window()._set_current_item(model, is_assembly=kind == "assembly")
        self._window()._on_save_as()

    def _on_batch_export(self) -> None:
        """Export every selected record into one directory, one file each."""
        selected = self._selected_items()
        if not selected:
            return

        labels = [label for label, _kind in BATCH_FORMAT_CHOICES]
        choice, accepted = QInputDialog.getItem(
            self, "Export Selected", "Format:", labels, 0, False
        )
        if not accepted:
            return
        kind = dict(BATCH_FORMAT_CHOICES)[choice]

        directory = QFileDialog.getExistingDirectory(self, "Choose export folder")
        if not directory:
            return

        results = self._window()._export_service.export_batch(
            [model for _kind, model in selected], directory, kind
        )
        failures = [(target, result) for target, result in results if not result.ok]
        exported = len(results) - len(failures)
        if failures:
            details = "\n".join(
                f"- {target.name}: {result.error}" for target, result in failures[:20]
            )
            if len(failures) > 20:
                details += f"\n- ... and {len(failures) - 20} more"
            QMessageBox.warning(
                self,
                "Export finished with errors",
                f"Exported {exported} of {len(results)} items to:\n{directory}\n\n"
                f"Failed:\n{details}",
            )
        else:
            QMessageBox.information(
                self,
                "Export complete",
                f"Exported {exported} items to:\n{directory}",
            )
        self._status(f"Batch export: {exported} exported, {len(failures)} failed")

    def _on_compare(self) -> None:
        """Open the selected lenses in the comparison dialog."""
        from ..dialogs.lens_comparison import LensComparisonDialog

        selected = [model for kind, model in self._selected_items() if kind == "lens"]
        if len(selected) < 2:
            return
        LensComparisonDialog(selected, self).exec()
