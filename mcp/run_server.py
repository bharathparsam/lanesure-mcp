"""Run from any working directory: python /path/to/mcp/run_server.py."""

import argparse
import json
import os
from pathlib import Path
from lanesure_mcp.access import Principal
from lanesure_mcp.server import create_server


def main():
    parser = argparse.ArgumentParser(description="LaneSure FastMCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args()
    if args.transport == "http":
        path = os.environ.get("LANESURE_MCP_TOKENS_FILE")
        if not path:
            parser.error("HTTP requires LANESURE_MCP_TOKENS_FILE with per-caller bearer tokens")
        try:
            values = json.loads(Path(path).read_text())
            if not isinstance(values, dict) or not values or any(len(t) < 32 for t in values):
                raise ValueError
            tokens = {t: Principal(**p) for t, p in values.items()}
        except (OSError, ValueError, TypeError):
            parser.error("Invalid token configuration; use a nonempty token-to-principal object with tokens of at least 32 characters")
        server = create_server(tokens=tokens)
        server.run(transport="http", host=args.host, port=args.port, show_banner=False)
    else:
        try:
            principal = Principal(os.environ["LANESURE_MCP_USER_ID"], os.environ["LANESURE_MCP_ROLE"])
        except (KeyError, ValueError):
            parser.error("STDIO requires LANESURE_MCP_USER_ID and LANESURE_MCP_ROLE from the trusted launcher")
        create_server(principal=principal).run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
