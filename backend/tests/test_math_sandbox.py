"""Comprehensive tests for the AuditProof AST-restricted Python math sandbox."""

from __future__ import annotations

import math

import pytest

from auditproof.engine.math_sandbox import (
    MathStep,
    SandboxEvalError,
    SandboxSecurityError,
    evaluate_math,
)


class TestMathStepContract:
    """Verify MathStep matches docs/API_CONTRACT.md exactly."""

    def test_apple_fy2023_yoy_contract_example(self) -> None:
        step = evaluate_math(
            "(rev_2023 - rev_2022) / rev_2022 * 100",
            inputs={"rev_2023": 383285.0, "rev_2022": 394328.0},
            step_id="math_1",
            description="Compute YoY revenue percentage change from FY2022 to FY2023",
            unit="%",
        )
        assert isinstance(step, MathStep)
        assert step.model_dump() == {
            "step_id": "math_1",
            "description": "Compute YoY revenue percentage change from FY2022 to FY2023",
            "expression": "(rev_2023 - rev_2022) / rev_2022 * 100",
            "inputs": {"rev_2023": 383285.0, "rev_2022": 394328.0},
            "result": -2.8005,
            "unit": "%",
            "sandbox_verified": True,
        }

    def test_default_metadata_fields(self) -> None:
        step = evaluate_math("2 + 3")
        assert step.step_id == "math_1"
        assert step.description == ""
        assert step.inputs == {}
        assert step.result == 5.0
        assert step.unit == ""
        assert step.sandbox_verified is True

    def test_custom_precision(self) -> None:
        step = evaluate_math(
            "(rev_2023 - rev_2022) / rev_2022 * 100",
            inputs={"rev_2023": 383285.0, "rev_2022": 394328.0},
            precision=2,
        )
        assert step.result == -2.8


class TestArithmeticAndHelpers:
    """Verify allowed arithmetic operators and whitelisted functions."""

    def test_binary_and_unary_operators(self) -> None:
        assert evaluate_math("10 + 5").result == 15.0
        assert evaluate_math("10 - 5").result == 5.0
        assert evaluate_math("10 * 5").result == 50.0
        assert evaluate_math("10 / 4").result == 2.5
        assert evaluate_math("10 // 4").result == 2.0
        assert evaluate_math("10 % 4").result == 2.0
        assert evaluate_math("2 ** 10").result == 1024.0
        assert evaluate_math("4 ** -1").result == 0.25
        assert evaluate_math("-7.5 + +2.5").result == -5.0

    def test_builtin_functions(self) -> None:
        assert evaluate_math("abs(-42.5)").result == 42.5
        assert evaluate_math("round(3.14159, 2)").result == 3.14
        assert evaluate_math("round(3.7)").result == 4.0
        assert evaluate_math("sum([10, 20, 30])").result == 60.0
        assert evaluate_math("sum((10, 20, 30), 5)").result == 65.0
        assert evaluate_math("sum(11512, 2763)").result == 14275.0
        assert evaluate_math("sum(11512, 2763, 500)").result == 14775.0
        assert evaluate_math("min([12, 4, 9])").result == 4.0
        assert evaluate_math("min((12, 4, 9))").result == 4.0
        assert evaluate_math("min(12, 4, 9)").result == 4.0
        assert evaluate_math("max([12, 4, 9])").result == 12.0
        assert evaluate_math("max((12, 4, 9))").result == 12.0
        assert evaluate_math("max(12, 4, 9)").result == 12.0

    def test_financial_helpers(self) -> None:
        yoy = evaluate_math(
            "yoy_growth(curr, prev)",
            inputs={"curr": 383285, "prev": 394328},
            unit="%",
        )
        assert yoy.result == -2.8005

        m = evaluate_math("margin(gp, rev)", inputs={"gp": 169148, "rev": 383285}, unit="%")
        assert m.result == 44.1311

        r = evaluate_math("ratio(ca, cl)", inputs={"ca": 143566, "cl": 145308})
        assert r.result == 0.988

        c = evaluate_math("cagr(start, end, n)", inputs={"start": 100, "end": 121, "n": 2}, unit="%")
        assert c.result == 10.0

    def test_negative_zero_normalized(self) -> None:
        step = evaluate_math("-0.0")
        assert step.result == 0.0
        assert not math.copysign(1.0, step.result) < 0


class TestEvalErrors:
    """Verify division by zero, NaN, Inf, and invalid math raise SandboxEvalError."""

    @pytest.mark.parametrize(
        "expression,inputs",
        [
            ("1 / 0", None),
            ("1 // 0", None),
            ("1 % 0", None),
            ("0 ** -1", None),
            ("(-1) ** 0.5", None),
            ("yoy_growth(100, 0)", None),
            ("margin(50, 0)", None),
            ("ratio(10, 0)", None),
            ("cagr(0, 100, 3)", None),
            ("cagr(100, 120, 0)", None),
            ("cagr(-100, 120, 2)", None),
            ("cagr(100, -120, 2)", None),
            ("10e308 * 10", None),
            ("x + 1", {"x": float("nan")}),
            ("x + 1", {"x": float("inf")}),
            ("x + 1", {"x": float("-inf")}),
            ("1e308 * 1e308", None),
        ],
    )
    def test_eval_errors(self, expression: str, inputs: dict[str, float] | None) -> None:
        with pytest.raises(SandboxEvalError):
            evaluate_math(expression, inputs=inputs)

    def test_wrong_arity_raises_eval_error(self) -> None:
        with pytest.raises(SandboxEvalError):
            evaluate_math("yoy_growth(100)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("margin(1, 2, 3)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("ratio(1)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("cagr(1, 2)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("min([])")
        with pytest.raises(SandboxEvalError):
            evaluate_math("max()")
        with pytest.raises(SandboxEvalError):
            evaluate_math("abs(1, 2)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("round(1.2, 2.5)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("sum()")
        with pytest.raises(SandboxEvalError):
            evaluate_math("sum(42)")
        with pytest.raises(SandboxEvalError):
            evaluate_math("sum([1, 2], 3, 4)")
        with pytest.raises(SandboxSecurityError):
            evaluate_math("sum(1, True)")
        with pytest.raises(SandboxSecurityError):
            evaluate_math("sum(1, '2')")


class TestSecurityBoundaries:
    """Adversarial inputs must raise SandboxSecurityError."""

    @pytest.mark.parametrize(
        "expression",
        [
            "__import__('os').system('calc')",
            "open('secret.txt')",
            "eval('1+1')",
            "exec('import os')",
            "(1).__class__.__base__",
            "(lambda x: x)(1)",
            "[x for x in [1, 2]]",
            "{x for x in [1, 2]}",
            "{'a': 1}",
            "(x for x in [1, 2])",
            "10 ** 1000000",
            "10 ** 101",
            "10 ** -101",
            "unknown_var + 1",
            "import os",
            "x = 1",
            "'hello'",
            "b'bytes'",
            "True + 1",
            "False * 5",
            "None",
            "[1, 2][0]",
            "[1] * 100000",
            "[1, 2] + [3, 4]",
            "[1, 2]",
            "round(1.234, ndigits=2)",
            "sum([1, 2], start=0)",
            "1 if True else 2",
            "1 and 2",
            "1 < 2",
            "~1",
            "1 | 2",
            "1 << 10",
            "f'{1}'",
            "(x := 1)",
            "min(*[1, 2])",
            "sum",
            "",
            "   ",
        ],
    )
    def test_blocked_expressions(self, expression: str) -> None:
        with pytest.raises(SandboxSecurityError):
            evaluate_math(expression)

    def test_boolean_input_rejected(self) -> None:
        with pytest.raises(SandboxSecurityError):
            evaluate_math("x + 1", inputs={"x": True})  # type: ignore[dict-item]

    def test_string_input_rejected(self) -> None:
        with pytest.raises(SandboxSecurityError):
            evaluate_math("x + 1", inputs={"x": "10"})  # type: ignore[dict-item]

    def test_ast_node_count_limit(self) -> None:
        # > 100 AST nodes
        expr = " + ".join(["1"] * 60)
        with pytest.raises(SandboxSecurityError):
            evaluate_math(expr)

    def test_ast_nesting_depth_limit(self) -> None:
        # Nesting depth > 20
        expr = "abs(" * 22 + "1" + ")" * 22
        with pytest.raises(SandboxSecurityError):
            evaluate_math(expr)

    def test_sandbox_security_error_is_value_error(self) -> None:
        assert issubclass(SandboxSecurityError, ValueError)
        assert issubclass(SandboxEvalError, ValueError)
