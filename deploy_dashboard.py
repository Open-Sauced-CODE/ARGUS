"""Run the ARGUS server from source: the built dashboard (dashboard/dist) plus the REST API.

    python deploy_dashboard.py --local     # local agent: real scans, SQLite state, 127.0.0.1:8742
    python deploy_dashboard.py 8000        # hosted preview: fictional sample data, no scanning

The local agent needs the Python dependencies in requirements-ci.txt (and OPA for the gate); the
desktop build (local_engine/desktop_main.py) wraps the same server in a tray app. The full route
list and request shapes are in docs/api/API_REFERENCE.md.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def main():
    parser = argparse.ArgumentParser(description="ARGUS Dual-Mode Web Server")
    parser.add_argument("positional_port", nargs="?", type=int, help="Optional port (e.g. 80 for EC2)")
    parser.add_argument("--port", type=int, default=None, help="Port to listen on (default: 8000, or 8742 with --local)")
    parser.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1 in local_agent, 0.0.0.0 in cloud_showcase)")
    parser.add_argument("--local", action="store_true", help="Run in zero-egress local_agent mode on 127.0.0.1:8742")
    args = parser.parse_args()

    if args.local:
        os.environ["ARGUS_RUNTIME_MODE"] = "local_agent"

    from backend.api_server import get_runtime_mode, run_server

    mode = get_runtime_mode()
    port = args.port or args.positional_port or (8742 if mode == "local_agent" else 8000)
    host = args.host or ("127.0.0.1" if mode == "local_agent" else "0.0.0.0")
    run_server(host=host, port=port)


if __name__ == "__main__":
    main()
