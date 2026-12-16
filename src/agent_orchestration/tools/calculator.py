"""Safe arithmetic over Decimal.

WHY not eval(): the expression comes from a model that read untrusted filing text. We parse
it with `ast` and allow only numbers, + - * /, unary minus and parentheses. Decimal avoids
float rounding in money maths.
"""

import ast
import operator
from collections.abc import Callable
from decimal import Decimal, InvalidOperation

_BINARY: dict[type[ast.operator], Callable[[Decimal, Decimal], Decimal]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def calculate(expression: str) -> Decimal:
    """Evaluate `expression`; raise ValueError for anything outside plain arithmetic."""
    return _eval(_parse(expression))


def _parse(expression: str) -> ast.expr:
    if len(expression) > 1000:
        raise ValueError("arithmetic expression is too long")
    try:
        return ast.parse(expression.strip(), mode="eval").body
    except SyntaxError as exc:
        raise ValueError("not a valid arithmetic expression") from exc


def operands(expression: str) -> set[Decimal]:
    """Numeric literals in a calculator expression that already passed validation."""
    return {
        Decimal(str(node.value))
        for node in ast.walk(_parse(expression))
        if isinstance(node, ast.Constant) and type(node.value) in (int, float)
    }


def _eval(node: ast.expr) -> Decimal:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        if isinstance(node.value, bool):
            raise ValueError("booleans are not allowed")
        return Decimal(str(node.value))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _eval(node.left), _eval(node.right)
        try:
            return _BINARY[type(node.op)](left, right)
        except (ZeroDivisionError, InvalidOperation) as exc:
            raise ValueError("division by zero or invalid operation") from exc
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand)
    raise ValueError(f"disallowed expression element: {type(node).__name__}")
