"""安全声明式表达式求值（用于用户配置的检定/效果公式，不走代码分支）。

仅允许数字/字符串/布尔常量、上下文变量、算术、比较、布尔与白名单函数；
禁止属性访问、下标、推导式、lambda、赋值等 Python 能力。
"""

from __future__ import annotations

import ast
import math
from typing import Any, Mapping, Callable


class DeclarativeFormulaError(ValueError):
    pass


def _clamp(value: Any, low: Any, high: Any) -> Any:
    return max(low, min(high, value))


_ALLOWED_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "min": min,
    "max": max,
    "abs": abs,
    "round": round,
    "int": int,
    "float": float,
    "clamp": _clamp,
}


def evaluate_formula(
    formula: str, context: Mapping[str, Any] | None = None
) -> Any:
    text = str(formula or "").strip()
    if not text:
        raise DeclarativeFormulaError("公式不能为空")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise DeclarativeFormulaError(f"公式语法错误：{exc}") from exc
    values = dict(context or {})

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)) or node.value is None:
                return node.value
            raise DeclarativeFormulaError("不支持的常量类型")
        if isinstance(node, ast.Name):
            if node.id in values:
                return values[node.id]
            if node.id in {"True", "False", "None"}:
                return {"True": True, "False": False, "None": None}[node.id]
            if node.id in _ALLOWED_FUNCTIONS:
                return _ALLOWED_FUNCTIONS[node.id]
            raise DeclarativeFormulaError(f"未知变量：{node.id}")
        if isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                return left // right
            if isinstance(node.op, ast.Mod):
                return left % right
            if isinstance(node.op, ast.Pow):
                if isinstance(right, (int, float)) and abs(right) > 100:
                    raise DeclarativeFormulaError("幂次过大")
                return left**right
            raise DeclarativeFormulaError("不支持的运算符")
        if isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            if isinstance(node.op, ast.USub):
                return -operand
            if isinstance(node.op, ast.UAdd):
                return +operand
            if isinstance(node.op, ast.Not):
                return not operand
            raise DeclarativeFormulaError("不支持的一元运算")
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(bool(_eval(item)) for item in node.values)
            if isinstance(node.op, ast.Or):
                return any(bool(_eval(item)) for item in node.values)
            raise DeclarativeFormulaError("不支持的布尔运算")
        if isinstance(node, ast.Compare):
            left = _eval(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = _eval(comparator)
                if isinstance(op, ast.Eq):
                    ok = left == right
                elif isinstance(op, ast.NotEq):
                    ok = left != right
                elif isinstance(op, ast.Lt):
                    ok = left < right
                elif isinstance(op, ast.LtE):
                    ok = left <= right
                elif isinstance(op, ast.Gt):
                    ok = left > right
                elif isinstance(op, ast.GtE):
                    ok = left >= right
                elif isinstance(op, ast.In):
                    ok = left in right
                elif isinstance(op, ast.NotIn):
                    ok = left not in right
                else:
                    raise DeclarativeFormulaError("不支持的比较运算")
                if not ok:
                    return False
                left = right
            return True
        if isinstance(node, ast.Call):
            func = _eval(node.func)
            if not callable(func) or getattr(func, "__name__", "") not in _ALLOWED_FUNCTIONS:
                raise DeclarativeFormulaError("只允许白名单函数")
            args = [_eval(arg) for arg in node.args]
            kwargs = {kw.arg: _eval(kw.value) for kw in node.keywords if kw.arg}
            return func(*args, **kwargs)
        if isinstance(node, ast.IfExp):
            return _eval(node.body) if bool(_eval(node.test)) else _eval(node.orelse)
        raise DeclarativeFormulaError(f"不支持的表达式节点：{type(node).__name__}")

    result = _eval(tree)
    if isinstance(result, float) and (math.isnan(result) or math.isinf(result)):
        raise DeclarativeFormulaError("公式结果不是有限数值")
    return result
