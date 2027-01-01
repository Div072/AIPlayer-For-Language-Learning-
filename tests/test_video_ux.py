"""Unit tests for VideoWidget click, double-click, wheel volume, OSD toast, and SubtitleOverlay click isolation."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

from PySide6.QtCore import QEventLoop, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from app.config import VOLUME_STEP
from app.models.subtitle import SubtitleCue
from app.services.mpv_service import configure_mpv_environment

configure_mpv_environment()

from app.ui.subtitle_overlay import SubtitleOverlay  # noqa: E402
from app.ui.video_widget import VideoWidget  # noqa: E402


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _wait_ms(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _left_click(event_type: QMouseEvent.Type) -> QMouseEvent:
    pos = QPointF(100.0, 100.0)
    return QMouseEvent(event_type, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)


def test_single_click_emits_clicked() -> None:
    app = _get_app()
    widget = VideoWidget(MagicMock())
    clicks: list[int] = []
    doubles: list[int] = []
    widget.clicked.connect(lambda: clicks.append(1))
    widget.double_clicked.connect(lambda: doubles.append(1))

    app.sendEvent(widget, _left_click(QMouseEvent.Type.MouseButtonPress))
    _wait_ms(260)

    assert len(clicks) == 1
    assert len(doubles) == 0


def test_double_click_cancels_single_click() -> None:
    app = _get_app()
    widget = VideoWidget(MagicMock())
    clicks: list[int] = []
    doubles: list[int] = []
    widget.clicked.connect(lambda: clicks.append(1))
    widget.double_clicked.connect(lambda: doubles.append(1))

    app.sendEvent(widget, _left_click(QMouseEvent.Type.MouseButtonPress))
    app.sendEvent(widget, _left_click(QMouseEvent.Type.MouseButtonDblClick))
    _wait_ms(260)

    assert len(clicks) == 0
    assert len(doubles) == 1


def test_wheel_event_emits_volume_delta() -> None:
    app = _get_app()
    widget = VideoWidget(MagicMock())
    deltas: list[int] = []
    widget.wheel_volume_delta.connect(deltas.append)

    up = QWheelEvent(
        QPointF(50, 50),
        QPointF(50, 50),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    down = QWheelEvent(
        QPointF(50, 50),
        QPointF(50, 50),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    app.sendEvent(widget, up)
    app.sendEvent(widget, down)
    assert deltas == [VOLUME_STEP, -VOLUME_STEP]


def test_subtitle_pill_swallows_clicks() -> None:
    app = _get_app()
    parent = VideoWidget(MagicMock())
    overlay = SubtitleOverlay(parent)
    parent.overlay_layout.addWidget(overlay)
    overlay.set_cues(SubtitleCue(index=0, start_time=0.0, end_time=2.0, text="Hallo Welt"), None)

    parent_clicks: list[int] = []
    parent.clicked.connect(lambda: parent_clicks.append(1))

    app.sendEvent(overlay.container, _left_click(QMouseEvent.Type.MouseButtonPress))
    _wait_ms(260)
    assert len(parent_clicks) == 0


def test_osd_show_and_hide() -> None:
    _get_app()
    widget = VideoWidget(MagicMock())
    widget.show_osd("Paused", timeout_ms=80)
    assert widget.osd_label.isHidden() is False
    assert widget.osd_label.text() == "Paused"
    _wait_ms(140)
    assert widget.osd_label.isHidden() is True
    assert widget.osd_label.text() == ""
