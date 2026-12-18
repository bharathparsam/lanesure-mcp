# LaneSure MCP server

A standalone repository for the six LaneSure MCP tools, built with FastMCP.

Tools: document search, exact document retrieval, read-only claims queries, decimal arithmetic, claim payable calculations and date calculations.

## Local setup

The LaneSure dataset and virtual environment are not included in this repository. Set `DATA_DIR` to the supplied folder containing `documents/` and `database/`.

This checkout is currently inside the participant-kit folder, so from this repository root:

```bash
export DATA_DIR="$(cd ../data && pwd)"
uv venv --python 3.12 mcp/.venv
uv pip install --python mcp/.venv/bin/python -r mcp/requirements.txt
export LANESURE_MCP_USER_ID=ST-003
export LANESURE_MCP_ROLE=claims_executive
mcp/.venv/bin/python mcp/run_server.py
```

After moving or cloning the repository, set `DATA_DIR` to the dataset's actual absolute path.

For retrieval, set `CHROMA_DATA_DIR` to an existing persistent index, or set `CHROMA_HOST`, `CHROMA_PORT` and `CHROMA_SSL`. `LANESURE_CHROMA_COLLECTION` defaults to `lanesure`. Chunks must carry `insurer: LaneSure` and an `access` classification of `public`, `customer`, `staff` or `manager`; customer chunks also need `customer_id`. Preserve `source`, `locator` and document applicability metadata. Use the ingestion collection's embedding configuration.

Caller identity comes from the trusted launcher, never model tool arguments. Keep a STDIO process bound to one caller. For a shared HTTP service, set `LANESURE_MCP_TOKENS_FILE` to a private JSON mapping of random bearer tokens (at least 32 characters) to objects containing `id` and `role`, then run with `--transport http --port 8002`. Connect at `http://127.0.0.1:8002/mcp` using the caller's bearer token.

Claim rules in `mcp/rules/claims.json` are tied to reviewed source hashes. Changed sources require rule review; calculations are estimates and never approve claims. The SQLite adaptation's required licence is preserved in `mcp/licenses/`.
