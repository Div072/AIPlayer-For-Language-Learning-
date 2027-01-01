"""Entry point for the AIPlayer Android/Mobile Jellyfin Companion Web Server."""

from __future__ import annotations

import socket

import uvicorn

from app.web.server import create_app


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


app = create_app()


def main() -> None:
    host = "0.0.0.0"
    port = 8000
    lan_ip = _detect_lan_ip()
    print("=" * 60)
    print("AIPlayer Mobile Web Companion (Jellyfin)")
    print(f"  Local:   http://127.0.0.1:{port}")
    print(f"  Android: http://{lan_ip}:{port}")
    print("  (Also works over Tailscale using your PC's Tailscale IP)")
    print("=" * 60)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
