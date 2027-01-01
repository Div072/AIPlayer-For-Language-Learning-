"""Searchable German subtitle transcript sidebar for click-to-jump navigation."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import (
    QDockWidget,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.subtitle import SubtitleCue
from app.ui.control_bar import format_timestamp


class _TranscriptSearchEdit(QLineEdit):
    """QLineEdit that notifies MainWindow when focused so single-key shortcuts pause cleanly."""

    focus_changed = Signal(bool)

    def focusInEvent(self, event: QFocusEvent) -> None:
        self.focus_changed.emit(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self.focus_changed.emit(False)
        super().focusOutEvent(event)


class TranscriptDrawer(QDockWidget):
    """Left-side dockable transcript allowing search and click-to-jump across subtitle cues."""

    cue_selected = Signal(float)  # cue.start_time
    search_focus_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Transcript", parent)
        self.setObjectName("transcriptDrawer")
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setMinimumWidth(300)

        self._cues: list[SubtitleCue] = []
        self._active_cue_index: int | None = None

        self._build_ui()

    def _build_ui(self) -> None:
        container = QWidget(self)
        root = QVBoxLayout(container)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self.search_edit = _TranscriptSearchEdit(container)
        self.search_edit.setPlaceholderText("Search German transcript...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._rebuild_list)
        self.search_edit.focus_changed.connect(self.search_focus_changed.emit)
        root.addWidget(self.search_edit)

        self.list_widget = QListWidget(container)
        self.list_widget.setWordWrap(True)
        self.list_widget.setStyleSheet(
            """
            QListWidget {
                background-color: #161b22;
                border: 1px solid #2d3340;
                color: #d8dee9;
                font-size: 12px;
                outline: none;
            }
            QListWidget::item {
                padding: 6px 8px;
                border-bottom: 1px solid #21262d;
            }
            QListWidget::item:hover {
                background-color: #21262d;
            }
            QListWidget::item:selected {
                background-color: #24406b;
                color: #ffffff;
            }
            """
        )
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        root.addWidget(self.list_widget, stretch=1)

        self.setWidget(container)

    def set_cues(self, cues: list[SubtitleCue]) -> None:
        self._cues = list(cues)
        self._active_cue_index = None
        self._rebuild_list()

    def _rebuild_list(self) -> None:
        query = self.search_edit.text().strip().lower()
        self.list_widget.clear()
        for cue in self._cues:
            single_line = " ".join(cue.text.split())
            if query and query not in single_line.lower():
                continue
            item = QListWidgetItem(f"[{format_timestamp(cue.start_time)}] {single_line}")
            item.setData(Qt.ItemDataRole.UserRole, cue.start_time)
            item.setData(Qt.ItemDataRole.UserRole + 1, cue.index)
            self.list_widget.addItem(item)
        if not query and self._active_cue_index is not None:
            self.set_active_cue_index(self._active_cue_index)

    def set_active_cue_index(self, cue_index: int | None) -> None:
        self._active_cue_index = cue_index
        if cue_index is None or self.search_edit.text().strip():
            return
        for row in range(self.list_widget.count()):
            item = self.list_widget.item(row)
            if item.data(Qt.ItemDataRole.UserRole + 1) == cue_index:
                self.list_widget.setCurrentRow(row)
                self.list_widget.scrollToItem(item)
                break

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        start_time = item.data(Qt.ItemDataRole.UserRole)
        if start_time is not None:
            self.cue_selected.emit(float(start_time))
