"""OpenGL-backed video rendering widget using mpv.MpvRenderContext."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QVBoxLayout, QWidget

import mpv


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

    def __init__(self, mpv_instance: mpv.MPV, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mpv = mpv_instance
        self._ctx: mpv.MpvRenderContext | None = None
        # Keep a strong reference to prevent ctypes callback garbage collection.
        self._proc_addr_wrapper = mpv.MpvGlGetProcAddressFn(_get_proc_address)

        self.setMinimumSize(640, 360)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.update_requested.connect(self._maybe_update, Qt.ConnectionType.QueuedConnection)
        self.frameSwapped.connect(self._on_frame_swapped)

        # Layout prepared for future interactive subtitle overlays (Milestone 2).
        self.overlay_layout = QVBoxLayout(self)
        self.overlay_layout.setContentsMargins(24, 16, 24, 24)
        self.overlay_layout.addStretch(1)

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
