"""Application entry point for the German AI Media Player."""

from __future__ import annotations

import sys

from app.services.mpv_service import configure_mpv_environment

# Must run before creating QApplication or importing mpv.
configure_mpv_environment()

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import APP_NAME  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)

    window = MainWindow()
    window.show()

    if len(sys.argv) > 1:
        window.open_file(sys.argv[1])

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
