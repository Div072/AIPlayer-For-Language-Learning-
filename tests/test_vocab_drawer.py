"""Unit tests for VocabDrawer listing, filtering, inline editing, deletion, and CSV export."""

from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtWidgets import QApplication, QComboBox, QPushButton

from app.services.db_service import DBService
from app.ui.vocab_drawer import VocabDrawer


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_vocab_drawer_displays_counts_and_filters(tmp_path: Path) -> None:
    _get_app()
    db = DBService(tmp_path / "vocab.db")
    try:
        db.upsert_vocab("der Tisch", status="new", part_of_speech="noun", gender="masculine")
        db.upsert_vocab("die Küche", status="learning", part_of_speech="noun", gender="feminine")
        db.upsert_vocab("tragen", status="known", part_of_speech="verb")

        drawer = VocabDrawer(db)
        assert drawer.table.rowCount() == 3
        assert "All: 3" in drawer.counts_label.text()
        assert "New: 1" in drawer.counts_label.text()
        assert "Learning: 1" in drawer.counts_label.text()
        assert "Known: 1" in drawer.counts_label.text()

        # Status filter
        idx_learning = drawer.status_filter.findData("learning")
        drawer.status_filter.setCurrentIndex(idx_learning)
        assert drawer.table.rowCount() == 1
        assert drawer.table.item(0, 0).text() == "die Küche"

        # Reset filter and search by query
        drawer.status_filter.setCurrentIndex(0)
        drawer.search_edit.setText("trag")
        assert drawer.table.rowCount() == 1
        assert drawer.table.item(0, 0).text() == "tragen"
        drawer.close()
    finally:
        db.close()


def test_vocab_drawer_inline_edit_and_delete(tmp_path: Path) -> None:
    _get_app()
    db = DBService(tmp_path / "vocab.db")
    try:
        db.upsert_vocab("das Kostüm", status="new", part_of_speech="noun", gender="neuter")
        drawer = VocabDrawer(db)
        changed: list[int] = []
        drawer.vocabulary_changed.connect(lambda: changed.append(1))

        # Inline status change to 'known'
        combo = drawer.table.cellWidget(0, 2)
        assert isinstance(combo, QComboBox)
        combo.setCurrentIndex(combo.findData("known"))
        assert db.get_vocab_by_lemma("das Kostüm").status == "known"
        assert len(changed) == 1

        # Delete row
        del_btn = drawer.table.cellWidget(0, 4)
        assert isinstance(del_btn, QPushButton)
        del_btn.click()
        assert db.get_vocab_by_lemma("das Kostüm") is None
        assert drawer.table.rowCount() == 0
        assert len(changed) == 2
        drawer.close()
    finally:
        db.close()


def test_vocab_drawer_export_csv_utf8_bom(tmp_path: Path) -> None:
    _get_app()
    db = DBService(tmp_path / "vocab.db")
    try:
        db.upsert_vocab("die Küche", status="learning", part_of_speech="noun", gender="feminine")
        drawer = VocabDrawer(db)
        csv_path = tmp_path / "export.csv"
        count = drawer.export_csv(csv_path)
        assert count == 1

        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        assert rows[0] == ["lemma", "part_of_speech", "gender", "status", "times_seen"]
        assert rows[1] == ["die Küche", "noun", "feminine", "learning", "1"]
        drawer.close()
    finally:
        db.close()
