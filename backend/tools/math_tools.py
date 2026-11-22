"""
tools/math_tools.py -- Safe calculator tool.

Uses Python's ast module to parse and evaluate mathematical expressions
without ever calling eval() on arbitrary code. Only numeric literals,
operators, and a whitelist of math functions are allowed.
"""

from __future__ import annotations

import ast
import logging
import math
import operator
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Allowed operators ──────────────────────────────────────────────────────
_OPERATORS = {
    ast.Add:  operator.add,
    ast.Sub:  operator.sub,
    ast.Mult: operator.mul,
    ast.Div:  operator.truediv,
    ast.Pow:  operator.pow,
    ast.Mod:  operator.mod,
    ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

# ── Allowed math functions ─────────────────────────────────────────────────
_FUNCTIONS = {
    "sqrt":  math.sqrt,
    "abs":   abs,
    "round": round,
    "floor": math.floor,
    "ceil":  math.ceil,
    "log":   math.log,
    "log10": math.log10,
    "sin":   math.sin,
    "cos":   math.cos,
    "tan":   math.tan,
    "pi":    math.pi,
    "e":     math.e,
}


def _safe_eval(node: ast.AST) -> Any:
    """Recursively evaluate an AST node. Raises ValueError for disallowed nodes."""
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)

    elif isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError(f"Disallowed constant type: {type(node.value)}")

    elif isinstance(node, ast.Name):
        if node.id in _FUNCTIONS:
            return _FUNCTIONS[node.id]
        raise ValueError(f"Unknown name: '{node.id}'")

    elif isinstance(node, ast.BinOp):
        op_fn = _OPERATORS.get(type(node.op))
        if op_fn is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        return op_fn(_safe_eval(node.left), _safe_eval(node.right))

    elif isinstance(node, ast.UnaryOp):
        op_fn = _OPERATORS.get(type(node.op))
        if op_fn is None:
            raise ValueError(f"Unsupported unary operator: {type(node.op).__name__}")
        return op_fn(_safe_eval(node.operand))

    elif isinstance(node, ast.Call):
        func = _safe_eval(node.func)
        if not callable(func):
            raise ValueError(f"Not callable: {func}")
        args = [_safe_eval(a) for a in node.args]
        return func(*args)

    elif isinstance(node, ast.Attribute):
        # Allow math.sqrt etc. as fallback
        obj = _safe_eval(node.value)
        attr = getattr(obj, node.attr, None)
        if attr is None or not callable(attr):
            raise ValueError(f"Disallowed attribute: {node.attr}")
        return attr

    else:
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")


def safe_calculate(expression: str) -> float:
    """
    Safely evaluate a math expression string.
    Returns float result or raises ValueError.
    """
    # Normalize: handle word operators
    expr = expression.strip()
    expr = re.sub(r'\bsquared\b', '**2', expr)
    expr = re.sub(r'\bcubed\b',   '**3', expr)
    expr = re.sub(r'\bto the power of\b', '**', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\btimes\b',   '*', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\bdivided by\b', '/', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\bplus\b',    '+', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\bminus\b',   '-', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\bmod\b',     '%', expr, flags=re.IGNORECASE)

    tree = ast.parse(expr, mode="eval")
    return _safe_eval(tree)


def _extract_expression(user_text: str) -> str:
    """
    Try to extract a math expression from natural language.

    "What is 25 times 4?" -> "25 * 4"
    "Calculate sqrt(144)" -> "sqrt(144)"
    "15 plus 30" -> "15 + 30"
    """
    text = user_text.lower()

    # Remove common question prefixes
    text = re.sub(
        r"^(what is|calculate|compute|solve|what'?s|evaluate|tell me|can you)\s*",
        "", text, flags=re.IGNORECASE
    ).strip().rstrip("?.")

    # Normalize spoken math
    text = re.sub(r'\btimes\b',      '*',   text)
    text = re.sub(r'\bdivided by\b', '/',   text)
    text = re.sub(r'\bplus\b',       '+',   text)
    text = re.sub(r'\bminus\b',      '-',   text)
    text = re.sub(r'\bsquared\b',    '**2', text)
    text = re.sub(r'\bcubed\b',      '**3', text)
    text = re.sub(r'\bmod\b',        '%',   text)
    text = re.sub(r'\bto the power of\b', '**', text)

    return text.strip()


def calculator_tool(user_text: str = "") -> str:
    """
    Tool handler: extract math expression from user text and evaluate it.

    Returns a plain string result, or an explanation if parsing fails.
    """
    try:
        expr = _extract_expression(user_text)
        result = safe_calculate(expr)

        # Format result cleanly
        if isinstance(result, float) and result == int(result):
            result_str = str(int(result))
        else:
            result_str = f"{result:.6g}"  # up to 6 significant figures, no trailing zeros

        logger.info("Calculator: '%s' = %s", expr, result_str)
        return f"The result of {expr} is {result_str}."

    except ZeroDivisionError:
        return "That expression involves division by zero, which is undefined."
    except (ValueError, SyntaxError) as e:
        logger.debug("Calculator could not parse '%s': %s", user_text, e)
        return (
            f"I could not parse that as a math expression. "
            f"Try phrasing it like: 'what is 25 times 4' or 'sqrt(144)'."
        )
    except OverflowError:
        return "That calculation produces a number too large to represent."
    except Exception as e:
        logger.exception("Calculator error: %s", e)
        return f"Calculator error: {e}"
