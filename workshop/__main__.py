"""Allow running as: python3 -m workshop"""
import os
from .server import run_server

if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG", "").strip() in ("1", "true")
    run_server(debug=debug)
