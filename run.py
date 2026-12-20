"""Launcher for the Modern Naval Warfare Tactical Simulation."""

from __future__ import annotations

import argparse
import webbrowser
from pathlib import Path

from server.app import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Modern Naval Warfare 2D Tactical Simulation")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--scenario", default="strait_intercept", help="Initial scenario id")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    server, runtime = create_server(
        base_dir=base_dir,
        host=args.host,
        port=args.port,
        initial_scenario=args.scenario,
    )
    url = f"http://{args.host}:{args.port}/"
    print("=" * 60)
    print("  MODERN NAVAL WARFARE TACTICAL SIMULATION (CIC 2D)")
    print("=" * 60)
    print(f"  Server running at: {url}")
    print(f"  Initial scenario : {args.scenario}")
    print("  Press Ctrl+C to stop.")
    print("=" * 60)

    if not args.no_browser:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down simulation server...")
    finally:
        runtime.stop()
        server.server_close()


if __name__ == "__main__":
    main()
