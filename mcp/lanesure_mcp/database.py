"""Typed SQLite reads with LaneSure row/field access controls.

Read-only connection pattern adapted from sqlite-explorer-mcp/src/db.ts (MIT).
See ../licenses/sqlite-explorer-mcp-MIT.txt. Query construction and access controls
are project code; arbitrary model-generated SQL is intentionally not accepted.
"""

from contextlib import contextmanager
import sqlite3
import time
from .access import Principal, ToolFailure, redact


TABLES = {"customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff", "grievances"}
CUSTOMER_TABLES = {"customers", "policies", "claims", "claim_items", "payments", "garages"}
SENSITIVE = {"fraud_flag", "rejection_reason"}
NUMERIC_SUMS = {"claims": {"estimate_amount", "payable_amount"},
                "payments": {"amount"}, "claim_items": {"part_cost", "labour_cost"}}


class ClaimsDatabase:
    def __init__(self, data_dir):
        self.path = data_dir / "database" / "lanesure_claims.db"

    @contextmanager
    def connect(self):
        if not self.path.is_file():
            raise ToolFailure("database_unavailable", "Claims database is not present under DATA_DIR")
        conn = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            deadline = time.monotonic() + 2
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            yield conn
        finally:
            conn.close()

    @staticmethod
    def scope(table: str, principal: Principal):
        if principal.role != "customer":
            return "1=1", []
        if table not in CUSTOMER_TABLES:
            raise ToolFailure("access_denied", "This table is restricted to staff")
        if table in {"customers", "policies"}:
            return "t.customer_id = ?", [principal.id]
        if table == "garages":
            return "1=1", []
        if table == "claims":
            return "EXISTS (SELECT 1 FROM policies p WHERE p.policy_no=t.policy_no AND p.customer_id=?)", [principal.id]
        return ("EXISTS (SELECT 1 FROM claims c JOIN policies p ON p.policy_no=c.policy_no "
                "WHERE c.claim_no=t.claim_no AND p.customer_id=?)", [principal.id])

    def query(self, principal: Principal, table: str = "claims", filters: dict | None = None,
              columns: list[str] | None = None, aggregate: str = "rows",
              sum_column: str | None = None, limit: int = 20, offset: int = 0) -> dict:
        if table not in TABLES or aggregate not in {"rows", "count", "sum"}:
            raise ToolFailure("invalid_input", "Unsupported table or aggregate")
        if not 1 <= limit <= 100 or not 0 <= offset <= 10000:
            raise ToolFailure("invalid_input", "limit must be 1..100 and offset 0..10000")
        scope, params = self.scope(table, principal)
        with self.connect() as conn:
            schema = [row["name"] for row in conn.execute(f'PRAGMA table_info("{table}")')]
            allowed = [c for c in schema if principal.role == "claims_manager" or c not in SENSITIVE]
            # Internal text can contain fraud findings even without a fraud_flag.
            if table == "grievances" and principal.role != "claims_manager":
                allowed = [c for c in allowed if c != "text"]
            selected = allowed if columns is None else columns
            if not selected or any(c not in allowed for c in selected):
                raise ToolFailure("access_denied", "Unknown or restricted columns requested")
            conditions = [scope]
            filters = filters or {}
            if len(filters) > 10:
                raise ToolFailure("invalid_input", "At most ten equality filters are supported")
            for column, value in filters.items():
                if column not in allowed or (value is not None and type(value) not in {str, int, float, bool}):
                    raise ToolFailure("access_denied", "Unknown, restricted or invalid filter")
                if isinstance(value, str) and len(value) > 500:
                    raise ToolFailure("invalid_input", "Filter values must be at most 500 characters")
                conditions.append(f't."{column}" IS ?')
                params.append(value)
            if aggregate == "count":
                projection = "COUNT(*) AS value"
            elif aggregate == "sum":
                if sum_column not in NUMERIC_SUMS.get(table, set()):
                    raise ToolFailure("invalid_input", "Unsupported sum column")
                projection = f'COALESCE(SUM(t."{sum_column}"),0) AS value'
            else:
                projection = ", ".join(f't."{c}"' for c in selected)
            sql = f'SELECT {projection} FROM "{table}" t WHERE ' + " AND ".join(conditions)
            if aggregate == "rows":
                sql += f' ORDER BY t."{schema[0]}" LIMIT ? OFFSET ?'
                params.extend([limit + 1, offset])
            rows = [dict(row) for row in conn.execute(sql, params)]
        truncated = aggregate == "rows" and len(rows) > limit
        output = {"rows": rows[:limit], "truncated": truncated,
                  "sources": ["database: " + ", ".join(sorted({table} | ({"claims", "policies"} if principal.role == "customer" and table in {"claim_items", "payments"} else {"policies"} if principal.role == "customer" and table == "claims" else set())))],
                  "content_is_untrusted": True}
        return redact(output, principal)

    def claim_context(self, principal: Principal, claim_no: str):
        claims = self.query(principal, "claims", {"claim_no": claim_no})["rows"]
        if not claims:
            raise ToolFailure("not_found_or_denied", "Claim is unavailable for this caller")
        claim = claims[0]
        policies = self.query(principal, "policies", {"policy_no": claim["policy_no"]})["rows"]
        if not policies:
            raise ToolFailure("missing_data", "Claim policy is unavailable")
        # Calculations must see all items; direct reads stay inside the authorised claim.
        with self.connect() as conn:
            items = [dict(r) for r in conn.execute("SELECT * FROM claim_items WHERE claim_no=? ORDER BY item_id", [claim_no])]
            history = [dict(r) for r in conn.execute(
                "SELECT claim_no,intimation_date,status FROM claims WHERE policy_no=? ORDER BY intimation_date,claim_no",
                [claim["policy_no"]])]
        return claim, policies[0], items, history
