"""OpenGL-backed video rendering widget using mpv.MpvRenderContext."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent, QOpenGLContext, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

import mpv

from app.config import VOLUME_STEP


def _get_proc_address(_ctx, name: bytes) -> int:
    gl_ctx = QOpenGLContext.currentContext()
    if gl_ctx is None:
        return 0
    addr = gl_ctx.getProcAddress(name)
    if addr is None:
        return 0
    return int(addr)


class VideoWidget(QOpenGLWidget):
    """Renders libmpv frames via OpenGL so Qt widgets can overlay cleanly."""

    update_requested = Signal()
    clicked = Signal()
    double_clicked = Signal()
    wheel_volume_delta = Signal(int)
    mouse_moved = Signal()

    _DOUBLE_CLICK_DELAY_MS = 180

    def __init__(self, mpv_instance: mpv.MPV, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mpv = mpv_instance
        self._ctx: mpv.MpvRenderContext | None = None
        # Keep a strong reference to prevent ctypes callback garbage collection.
        self._proc_addr_wrapper = mpv.MpvGlGetProcAddressFn(_get_proc_address)

        self.setMinimumSize(640, 360)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.update_requested.connect(self._maybe_update, Qt.ConnectionType.QueuedConnection)
        self.frameSwapped.connect(self._on_frame_swapped)

        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(self._DOUBLE_CLICK_DELAY_MS)
        self._click_timer.timeout.connect(self.clicked.emit)

        # Layout prepared for OSD toast (top) and interactive subtitle overlay (bottom).
        self.overlay_layout = QVBoxLayout(self)
        self.overlay_layout.setContentsMargins(24, 16, 24, 24)

        self.osd_label = QLabel("", self)
        self.osd_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.osd_label.setStyleSheet(
            """
            QLabel {
                background-color: rgba(12, 14, 18, 195);
                border: 1px solid rgba(255, 255, 255, 32);
                border-radius: 8px;
                color: #f0f6fc;
                font-size: 14px;
                font-weight: 600;
                padding: 6px 14px;
            }
            """
        )
        self.osd_label.setVisible(False)
        self.overlay_layout.addWidget(
            self.osd_label,
            alignment=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
        )
        self.overlay_layout.addStretch(1)

        self._osd_timer = QTimer(self)
        self._osd_timer.setSingleShot(True)
        self._osd_timer.timeout.connect(self.hide_osd)

    def show_osd(self, text: str, timeout_ms: int = 1100) -> None:
        """Briefly display a translucent status toast at the top-center of the video."""
        self.osd_label.setText(text)
        self.osd_label.setVisible(bool(text))
        if timeout_ms > 0 and text:
            self._osd_timer.start(timeout_ms)
        else:
            self._osd_timer.stop()

    def hide_osd(self) -> None:
        self.osd_label.setText("")
        self.osd_label.setVisible(False)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.start(self._DOUBLE_CLICK_DELAY_MS)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.mouse_moved.emit()
        super().mouseMoveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta_y = event.angleDelta().y()
        if delta_y != 0:
            self.wheel_volume_delta.emit(VOLUME_STEP if delta_y > 0 else -VOLUME_STEP)
            event.accept()
            return
        super().wheelEvent(event)

    def initializeGL(self) -> None:
        if self._ctx is not None:
            return
        self._ctx = mpv.MpvRenderContext(
            self._mpv,
            "opengl",
            opengl_init_params={"get_proc_address": self._proc_addr_wrapper},
        )
        self._ctx.update_cb = self._on_mpv_update

    def _on_mpv_update(self) -> None:
        self.update_requested.emit()

    def _maybe_update(self) -> None:
        if self._ctx is not None:
            try:
                if self._ctx.update():
                    self.update()
            except Exception:
                pass

    def _on_frame_swapped(self) -> None:
        if self._ctx is not None:
            try:
                self._ctx.report_swap()
            except Exception:
                pass

    def paintGL(self) -> None:
        if self._ctx is None:
            return
        ratio = self.devicePixelRatioF()
        width = max(1, int(self.width() * ratio))
        height = max(1, int(self.height() * ratio))
        fbo = self.defaultFramebufferObject()
        self._ctx.render(
            flip_y=True,
            opengl_fbo={"w": width, "h": height, "fbo": fbo},
            block_for_target_time=False,
        )

    def shutdown(self) -> None:
        """Free the MpvRenderContext before mpv.terminate() is called."""
        if self._ctx is not None:
            try:
                self._ctx.update_cb = None
            except Exception:
                pass
            try:
                self.makeCurrent()
                self._ctx.free()
            except Exception:
                pass
            finally:
                self._ctx = None
                try:
                    self.doneCurrent()
                except Exception:
                    pass
