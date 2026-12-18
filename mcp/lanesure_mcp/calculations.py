"""Bounded arithmetic with the calculator MCP's calculate(expression) interface.

This is a new decimal/AST implementation; no upstream eval implementation is used.
"""

import ast
from datetime import datetime, timedelta
from decimal import Decimal, DecimalException, localcontext
from .access import ToolFailure


def calculate(expression: str) -> dict:
    if not expression.strip() or len(expression) > 512:
        raise ToolFailure("invalid_input", "Expression must contain 1 to 512 characters")
    try:
        nesting = 0
        for char in expression:
            nesting += (char == "(") - (char == ")")
            if nesting > 20:
                raise ValueError("Expression nesting is too deep")
        tree = ast.parse(expression, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 100:
            raise ValueError("Expression is too complex")

        def visit(node, depth=0):
            if depth > 20:
                raise ValueError("Expression nesting is too deep")
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                result = Decimal(ast.get_source_segment(expression, node).replace("_", ""))
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                result = visit(node.operand, depth + 1)
                if isinstance(node.op, ast.USub):
                    result = -result
            elif isinstance(node, ast.BinOp):
                left, right = visit(node.left, depth + 1), visit(node.right, depth + 1)
                if isinstance(node.op, ast.Add): result = left + right
                elif isinstance(node.op, ast.Sub): result = left - right
                elif isinstance(node.op, ast.Mult): result = left * right
                elif isinstance(node.op, ast.Div): result = left / right
                elif isinstance(node.op, ast.Mod): result = left % right
                elif isinstance(node.op, ast.Pow) and right == right.to_integral_value() and abs(right) <= 12:
                    result = left ** int(right)
                else: raise ValueError("Only +, -, *, /, %, and integer powers from -12 to 12 are allowed")
            else:
                raise ValueError("Only numeric literals and arithmetic operators are allowed")
            if not result.is_finite() or abs(result) > Decimal("1e18"):
                raise ValueError("Result is not finite or exceeds 1e18")
            return result

        with localcontext() as ctx:
            ctx.prec = 40
            result = visit(tree.body)
        return {"result": format(result, "f"), "arithmetic": "decimal", "precision": 40}
    except (SyntaxError, ValueError, DecimalException, RecursionError) as exc:
        raise ToolFailure("invalid_expression", str(exc)) from None


def parse_time(value: str) -> datetime:
    try:
        if value == "today":
            value = "2026-12-18"
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ToolFailure("invalid_date", "Use an ISO date or timestamp, or 'today' for 2026-12-18") from None


def completed_months(start, end):
    if end < start:
        raise ToolFailure("invalid_date", "End date precedes start date")
    return (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)


def calculate_dates(operation: str, start: str, end: str | None = None,
                    amount: int = 0, unit: str = "days") -> dict:
    a = parse_time(start)
    try:
        if operation == "add":
            if unit not in {"days", "hours"} or abs(amount) > 365000:
                raise ToolFailure("invalid_input", "Use calendar days or elapsed hours with a bounded amount")
            result = a + timedelta(**{unit: amount})
            return {"result": result.isoformat(), "convention": f"{amount} {unit} after start; start is day zero"}
        if end is None:
            raise ToolFailure("invalid_input", "end is required for elapsed and completed_months")
        b = parse_time(end)
        if (a.tzinfo is None) != (b.tzinfo is None):
            raise ToolFailure("invalid_date", "Both timestamps must use the same timezone-awareness convention")
        if operation == "completed_months":
            return {"result": completed_months(a.date(), b.date()), "unit": "completed_months"}
        if operation == "elapsed":
            delta = b - a
            seconds = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000
            if unit not in {"days", "hours"}:
                raise ToolFailure("invalid_input", "Use days or hours")
            return {"result": format((seconds / (86400 if unit == "days" else 3600)).normalize(), "f"), "unit": unit}
        raise ToolFailure("invalid_input", "Use add, elapsed, or completed_months")
    except (OverflowError, TypeError):
        raise ToolFailure("invalid_date", "Date calculation is outside the supported range") from None
