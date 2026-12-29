"""AST-restricted Python math sandbox for AuditProof.

Zero Mental Math trust boundary: all financial calculations run through this
strictly whitelisted AST evaluator without using ``eval()`` or ``exec()``.
"""

from __future__ import annotations

import ast
import math
import operator
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

MAX_AST_NODES = 100
MAX_AST_DEPTH = 20
MAX_EXPONENT = 100
MAX_ROUND_DIGITS = 100


class SandboxSecurityError(ValueError):
    """Raised when an expression violates AST security or resource limits."""


class SandboxEvalError(ValueError):
    """Raised when a safe expression fails arithmetic or domain evaluation."""


class MathStep(BaseModel):
    """Verified Python sandbox calculation step (matches docs/API_CONTRACT.md)."""

    step_id: str
    description: str
    expression: str
    inputs: dict[str, float]
    result: float
    unit: str = ""
    sandbox_verified: bool = True


_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _ensure_finite_number(value: Any, *, context: str = "value") -> float:
    """Validate that value is a real, non-boolean, finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SandboxSecurityError(f"Expected numeric {context}, got {type(value).__name__}.")
    try:
        result = float(value)
    except OverflowError as exc:
        raise SandboxEvalError(f"Numeric overflow in {context}.") from exc
    if not math.isfinite(result):
        raise SandboxEvalError(f"Non-finite numeric result in {context}: {result!r}.")
    return result


def _ensure_number_sequence(value: Any, *, func_name: str) -> list[float]:
    if not isinstance(value, (list, tuple)):
        raise SandboxEvalError(f"{func_name}() expects a list or tuple of numbers.")
    return [_ensure_finite_number(item, context=f"{func_name}() item") for item in value]


def _fn_abs(*args: Any) -> float:
    if len(args) != 1:
        raise SandboxEvalError(f"abs() expects exactly 1 argument, got {len(args)}.")
    return _ensure_finite_number(abs(_ensure_finite_number(args[0], context="abs() arg")))


def _fn_round(*args: Any) -> float:
    if len(args) not in (1, 2):
        raise SandboxEvalError(f"round() expects 1 or 2 arguments, got {len(args)}.")
    value = _ensure_finite_number(args[0], context="round() value")
    if len(args) == 1:
        return _ensure_finite_number(round(value), context="round() result")
    ndigits_raw = _ensure_finite_number(args[1], context="round() ndigits")
    if not ndigits_raw.is_integer():
        raise SandboxEvalError(f"round() ndigits must be an integer, got {ndigits_raw}.")
    ndigits = int(ndigits_raw)
    if abs(ndigits) > MAX_ROUND_DIGITS:
        raise SandboxSecurityError(
            f"round() ndigits out of allowed range [-{MAX_ROUND_DIGITS}, {MAX_ROUND_DIGITS}]."
        )
    return _ensure_finite_number(round(value, ndigits), context="round() result")


def _fn_sum(*args: Any) -> float:
    if len(args) == 0:
        raise SandboxEvalError("sum() expects at least 1 argument.")
    if isinstance(args[0], (list, tuple)):
        if len(args) not in (1, 2):
            raise SandboxEvalError(f"sum() expects 1 or 2 arguments, got {len(args)}.")
        items = _ensure_number_sequence(args[0], func_name="sum")
        start = 0.0 if len(args) == 1 else _ensure_finite_number(args[1], context="sum() start")
        return _ensure_finite_number(sum(items, start), context="sum() result")
    if len(args) >= 2:
        items = [_ensure_finite_number(arg, context="sum() arg") for arg in args]
        return _ensure_finite_number(sum(items), context="sum() result")
    raise SandboxEvalError("sum() expects a list or tuple of numbers.")


def _fn_min_max(func: Callable[..., float], name: str, *args: Any) -> float:
    if len(args) == 0:
        raise SandboxEvalError(f"{name}() expects at least 1 argument.")
    if len(args) == 1 and isinstance(args[0], (list, tuple)):
        items = _ensure_number_sequence(args[0], func_name=name)
        if not items:
            raise SandboxEvalError(f"{name}() received an empty sequence.")
        return _ensure_finite_number(func(items), context=f"{name}() result")
    items = [_ensure_finite_number(arg, context=f"{name}() arg") for arg in args]
    return _ensure_finite_number(func(items), context=f"{name}() result")


def _fn_min(*args: Any) -> float:
    return _fn_min_max(min, "min", *args)


def _fn_max(*args: Any) -> float:
    return _fn_min_max(max, "max", *args)


def _fn_yoy_growth(*args: Any) -> float:
    if len(args) != 2:
        raise SandboxEvalError(f"yoy_growth() expects 2 arguments, got {len(args)}.")
    current = _ensure_finite_number(args[0], context="yoy_growth() current")
    previous = _ensure_finite_number(args[1], context="yoy_growth() previous")
    if previous == 0.0:
        raise SandboxEvalError("Division by zero in yoy_growth().")
    return _ensure_finite_number(((current - previous) / previous) * 100.0, context="yoy_growth()")


def _fn_margin(*args: Any) -> float:
    if len(args) != 2:
        raise SandboxEvalError(f"margin() expects 2 arguments, got {len(args)}.")
    part = _ensure_finite_number(args[0], context="margin() part")
    whole = _ensure_finite_number(args[1], context="margin() whole")
    if whole == 0.0:
        raise SandboxEvalError("Division by zero in margin().")
    return _ensure_finite_number((part / whole) * 100.0, context="margin()")


def _fn_ratio(*args: Any) -> float:
    if len(args) != 2:
        raise SandboxEvalError(f"ratio() expects 2 arguments, got {len(args)}.")
    numerator = _ensure_finite_number(args[0], context="ratio() numerator")
    denominator = _ensure_finite_number(args[1], context="ratio() denominator")
    if denominator == 0.0:
        raise SandboxEvalError("Division by zero in ratio().")
    return _ensure_finite_number(numerator / denominator, context="ratio()")


def _fn_cagr(*args: Any) -> float:
    if len(args) != 3:
        raise SandboxEvalError(f"cagr() expects 3 arguments, got {len(args)}.")
    start = _ensure_finite_number(args[0], context="cagr() start")
    end = _ensure_finite_number(args[1], context="cagr() end")
    periods = _ensure_finite_number(args[2], context="cagr() periods")
    if start <= 0.0:
        raise SandboxEvalError("cagr() start value must be strictly positive.")
    if end < 0.0:
        raise SandboxEvalError("cagr() end value must be non-negative.")
    if periods <= 0.0:
        raise SandboxEvalError("cagr() periods must be strictly positive.")
    try:
        raw = ((end / start) ** (1.0 / periods) - 1.0) * 100.0
    except (ZeroDivisionError, OverflowError) as exc:
        raise SandboxEvalError(f"Error computing cagr(): {exc}") from exc
    return _ensure_finite_number(raw, context="cagr()")


_ALLOWED_FUNCS: dict[str, Callable[..., float]] = {
    "abs": _fn_abs,
    "round": _fn_round,
    "min": _fn_min,
    "max": _fn_max,
    "sum": _fn_sum,
    "yoy_growth": _fn_yoy_growth,
    "margin": _fn_margin,
    "ratio": _fn_ratio,
    "cagr": _fn_cagr,
}


def _check_ast_limits(tree: ast.AST) -> None:
    """Enforce maximum AST node count and nesting depth before evaluation."""
    node_count = sum(1 for _ in ast.walk(tree))
    if node_count > MAX_AST_NODES:
        raise SandboxSecurityError(
            f"Expression AST exceeds max node count ({node_count} > {MAX_AST_NODES})."
        )

    def _depth(node: ast.AST) -> int:
        children = list(ast.iter_child_nodes(node))
        if not children:
            return 1
        return 1 + max(_depth(child) for child in children)

    depth = _depth(tree)
    if depth > MAX_AST_DEPTH:
        raise SandboxSecurityError(
            f"Expression AST exceeds max nesting depth ({depth} > {MAX_AST_DEPTH})."
        )


def _eval_node(node: ast.AST, inputs: dict[str, float]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, inputs)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise SandboxSecurityError(
                f"Disallowed constant type: {type(node.value).__name__}."
            )
        return _ensure_finite_number(node.value, context="constant")

    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise SandboxSecurityError(f"Disallowed name context: {type(node.ctx).__name__}.")
        if node.id in inputs:
            return inputs[node.id]
        raise SandboxSecurityError(f"Unknown or disallowed identifier: {node.id!r}.")

    if isinstance(node, ast.UnaryOp):
        unary_fn = _UNARY_OPS.get(type(node.op))
        if unary_fn is None:
            raise SandboxSecurityError(
                f"Disallowed unary operator: {type(node.op).__name__}."
            )
        operand = _ensure_finite_number(_eval_node(node.operand, inputs), context="unary operand")
        return _ensure_finite_number(unary_fn(operand), context="unary result")

    if isinstance(node, ast.BinOp):
        bin_fn = _BIN_OPS.get(type(node.op))
        if bin_fn is None:
            raise SandboxSecurityError(
                f"Disallowed binary operator: {type(node.op).__name__}."
            )
        left = _ensure_finite_number(_eval_node(node.left, inputs), context="left operand")
        right = _ensure_finite_number(_eval_node(node.right, inputs), context="right operand")

        if isinstance(node.op, ast.Pow) and (right > MAX_EXPONENT or right < -MAX_EXPONENT):
            raise SandboxSecurityError(
                f"Exponent out of allowed range [-{MAX_EXPONENT}, {MAX_EXPONENT}]: {right}."
            )

        try:
            raw = bin_fn(left, right)
        except (ZeroDivisionError, OverflowError) as exc:
            raise SandboxEvalError(f"Arithmetic error ({type(node.op).__name__}): {exc}") from exc

        if isinstance(raw, complex):
            raise SandboxEvalError("Complex numeric results are not supported.")
        return _ensure_finite_number(raw, context="binary result")

    if isinstance(node, ast.List):
        return [
            _ensure_finite_number(_eval_node(elt, inputs), context="list element")
            for elt in node.elts
        ]

    if isinstance(node, ast.Tuple):
        return tuple(
            _ensure_finite_number(_eval_node(elt, inputs), context="tuple element")
            for elt in node.elts
        )

    if isinstance(node, ast.Call):
        if node.keywords:
            raise SandboxSecurityError("Keyword arguments are not allowed in sandbox calls.")
        if not isinstance(node.func, ast.Name):
            raise SandboxSecurityError("Only direct calls to whitelisted functions are allowed.")
        fn = _ALLOWED_FUNCS.get(node.func.id)
        if fn is None:
            raise SandboxSecurityError(f"Disallowed function call: {node.func.id!r}.")
        args = [_eval_node(arg, inputs) for arg in node.args]
        return fn(*args)

    raise SandboxSecurityError(f"Disallowed AST node: {type(node).__name__}.")


def evaluate_math(
    expression: str,
    inputs: dict[str, float] | None = None,
    *,
    step_id: str = "math_1",
    description: str = "",
    unit: str = "",
    precision: int = 4,
) -> MathStep:
    """Safely evaluate a financial math expression inside an AST whitelist sandbox."""
    if not isinstance(expression, str) or not expression.strip():
        raise SandboxSecurityError("Expression must be a non-empty string.")

    normalized_inputs: dict[str, float] = {}
    if inputs is not None:
        for key, value in inputs.items():
            if not isinstance(key, str):
                raise SandboxSecurityError(
                    f"Input variable name must be str, got {type(key).__name__}."
                )
            normalized_inputs[key] = _ensure_finite_number(value, context=f"input {key!r}")

    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise SandboxSecurityError(f"Invalid or disallowed expression syntax: {exc}") from exc

    _check_ast_limits(tree)
    raw_result = _eval_node(tree, normalized_inputs)
    result = _ensure_finite_number(raw_result, context="final result")
    rounded = _ensure_finite_number(round(result, precision), context="rounded result")
    if rounded == 0.0:
        rounded = 0.0

    return MathStep(
        step_id=step_id,
        description=description,
        expression=expression,
        inputs=normalized_inputs,
        result=rounded,
        unit=unit,
        sandbox_verified=True,
    )
