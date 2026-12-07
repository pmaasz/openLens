"""
OpenLens PySide6 Lens Comparison Dialog
Side-by-side metrics for selected library lenses
"""

from typing import List, Optional

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...lens import Lens
from ...lens_comparator import COMPARISON_COLUMNS, LensComparator, format_comparison_value


class LensComparisonDialog(QDialog):
    """Show one row per lens with its first-order and aberration metrics."""

    def __init__(self, lenses: List[Lens], parent=None) -> None:
        """Compare *lenses* and fill the table."""
        super().__init__(parent)
        self.setWindowTitle("Compare Lenses")
        self.resize(1100, 420)

        self._comparator = LensComparator()
        for lens in lenses:
            self._comparator.add_lens(lens)
        self.results = self._comparator.compare()

        layout = QVBoxLayout(self)
        headers = [label for label, _attr, _fmt, _scale in COMPARISON_COLUMNS] + ["Warnings"]
        self._table = QTableWidget(len(self.results), len(headers))
        self._table.setHorizontalHeaderLabels(headers)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)

        for row, result in enumerate(self.results):
            for column, (_label, attr, fmt, scale) in enumerate(COMPARISON_COLUMNS):
                text = format_comparison_value(getattr(result, attr), fmt, scale)
                self._table.setItem(row, column, QTableWidgetItem(text))
            warnings = "; ".join(result.warnings) if result.warnings else "-"
            self._table.setItem(row, len(COMPARISON_COLUMNS), QTableWidgetItem(warnings))
        self._table.resizeColumnsToContents()
        layout.addWidget(self._table)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        export_btn = QPushButton("Export CSV...")
        export_btn.clicked.connect(self._on_export_csv)
        buttons.addWidget(export_btn)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

    def _on_export_csv(self) -> None:
        """Write the comparison to a CSV chosen by the user."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Comparison", "lens-comparison.csv", "CSV Files (*.csv);;All Files (*)"
        )
        if not path:
            return
        error: Optional[str] = self._comparator.export_to_csv(path)
        if error:
            QMessageBox.warning(self, "Export failed", error)
        else:
            QMessageBox.information(self, "Export complete", f"Saved comparison to:\n{path}")
