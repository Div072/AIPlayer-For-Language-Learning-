"""Dockable Vocabulary Drawer for browsing, searching, editing, deleting, and exporting saved words."""

from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFocusEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.subtitle import VALID_VOCAB_STATUSES
from app.services.db_service import DBService

_GENDER_COLORS = {
    "masculine": "#58a6ff",
    "feminine": "#ff7b72",
    "neuter": "#7ee787",
}


class _SearchLineEdit(QLineEdit):
    """QLineEdit that notifies MainWindow when focused so single-key shortcuts pause cleanly."""

    focus_changed = Signal(bool)

    def focusInEvent(self, event: QFocusEvent) -> None:
        self.focus_changed.emit(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self.focus_changed.emit(False)
        super().focusOutEvent(event)


class VocabDrawer(QDockWidget):
    """Side drawer displaying saved vocabulary with search, filter, inline edits, and CSV export."""

    vocabulary_changed = Signal()
    search_focus_changed = Signal(bool)

    def __init__(self, db_service: DBService, parent: QWidget | None = None) -> None:
        super().__init__("Vocabulary", parent)
        self.db_service = db_service
        self.setObjectName("vocabDrawer")
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setMinimumWidth(340)

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        container = QWidget(self)
        root = QVBoxLayout(container)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # Summary counts
        self.counts_label = QLabel("All: 0 · New: 0 · Learning: 0 · Known: 0")
        self.counts_label.setStyleSheet("color: #9fb1c8; font-size: 12px;")
        root.addWidget(self.counts_label)

        # Search + status filter row
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)

        self.search_edit = _SearchLineEdit(container)
        self.search_edit.setPlaceholderText("Search saved vocabulary...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.refresh)
        self.search_edit.focus_changed.connect(self.search_focus_changed.emit)
        filter_row.addWidget(self.search_edit, stretch=1)

        self.status_filter = QComboBox(container)
        self.status_filter.addItem("All", "")
        self.status_filter.addItem("New", "new")
        self.status_filter.addItem("Learning", "learning")
        self.status_filter.addItem("Known", "known")
        self.status_filter.currentIndexChanged.connect(self.refresh)
        filter_row.addWidget(self.status_filter)

        root.addLayout(filter_row)

        # Table
        self.table = QTableWidget(0, 5, container)
        self.table.setHorizontalHeaderLabels(["Lemma", "POS", "Status", "Seen", ""])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            """
            QTableWidget {
                background-color: #161b22;
                alternate-background-color: #1b212c;
                border: 1px solid #2d3340;
                gridline-color: #262b36;
                color: #e6e9ef;
                font-size: 12px;
            }
            QHeaderView::section {
                background-color: #21262d;
                color: #b1bac4;
                border: none;
                border-bottom: 1px solid #30363d;
                padding: 4px 6px;
                font-weight: 600;
            }
            """
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(4, 34)
        root.addWidget(self.table, stretch=1)

        # Footer row
        footer = QHBoxLayout()
        footer.addStretch(1)

        self.export_btn = QPushButton("Export CSV...", container)
        self.export_btn.clicked.connect(self._prompt_export_csv)
        footer.addWidget(self.export_btn)
        root.addLayout(footer)

        self.setWidget(container)

    def refresh(self) -> None:
        all_entries = self.db_service.list_vocab()
        counts = {"new": 0, "learning": 0, "known": 0}
        for entry in all_entries:
            if entry.status in counts:
                counts[entry.status] += 1
        self.counts_label.setText(
            f"All: {len(all_entries)} · New: {counts['new']} · "
            f"Learning: {counts['learning']} · Known: {counts['known']}"
        )

        status_val = str(self.status_filter.currentData() or "") or None
        query = self.search_edit.text().strip()
        entries = self.db_service.list_vocab(status=status_val, query=query)

        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            lemma_item = QTableWidgetItem(entry.lemma)
            color_hex = _GENDER_COLORS.get(entry.gender or "")
            if color_hex:
                lemma_item.setForeground(QColor(color_hex))
            self.table.setItem(row, 0, lemma_item)

            pos_item = QTableWidgetItem(entry.part_of_speech or "")
            pos_item.setForeground(QColor("#9fb1c8"))
            self.table.setItem(row, 1, pos_item)

            status_combo = QComboBox(self.table)
            status_combo.setStyleSheet("QComboBox { min-width: 78px; padding: 2px 4px; font-size: 11px; }")
            for st in VALID_VOCAB_STATUSES:
                status_combo.addItem(st.capitalize(), st)
            cur_idx = status_combo.findData(entry.status)
            status_combo.setCurrentIndex(max(0, cur_idx))
            status_combo.currentIndexChanged.connect(
                lambda _idx, lem=entry.lemma, cb=status_combo: self._on_status_changed(lem, str(cb.currentData()))
            )
            self.table.setCellWidget(row, 2, status_combo)

            seen_item = QTableWidgetItem(str(entry.times_seen))
            seen_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 3, seen_item)

            del_btn = QPushButton("×", self.table)
            del_btn.setToolTip(f"Remove {entry.lemma}")
            del_btn.setStyleSheet(
                "QPushButton { background: transparent; border: none; color: #ff7b72; padding: 0; font-size: 14px; }"
                "QPushButton:hover { color: #ffa198; }"
            )
            del_btn.clicked.connect(lambda _checked, lem=entry.lemma: self._on_delete_clicked(lem))
            self.table.setCellWidget(row, 4, del_btn)

    def _on_status_changed(self, lemma: str, new_status: str) -> None:
        self.db_service.upsert_vocab(lemma=lemma, status=new_status)
        self.refresh()
        self.vocabulary_changed.emit()

    def _on_delete_clicked(self, lemma: str) -> None:
        self.db_service.delete_vocab(lemma)
        self.refresh()
        self.vocabulary_changed.emit()

    def export_csv(self, output_path: str | Path) -> int:
        """Export currently filtered vocabulary entries to UTF-8-BOM CSV."""
        status_val = str(self.status_filter.currentData() or "") or None
        query = self.search_edit.text().strip()
        entries = self.db_service.list_vocab(status=status_val, query=query)

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["lemma", "part_of_speech", "gender", "status", "times_seen"])
            for entry in entries:
                writer.writerow([
                    entry.lemma,
                    entry.part_of_speech or "",
                    entry.gender or "",
                    entry.status,
                    entry.times_seen,
                ])
        return len(entries)

    def _prompt_export_csv(self) -> None:
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Vocabulary to CSV",
            "vocabulary.csv",
            "CSV Files (*.csv);;All Files (*)",
        )
        if file_path:
            self.export_csv(file_path)
