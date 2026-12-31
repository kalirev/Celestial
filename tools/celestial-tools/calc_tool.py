#!/usr/bin/env python3
"""
calc: the exact-arithmetic tool the model calls instead of doing sums in its head.

Input: list of lines "name = expression". Later lines may use earlier names.
Only numbers, + - * / ** %, parentheses and whitelisted math functions are allowed:
no attribute access, no imports, no strings. Safe to expose to a model.
"""
import ast
import math

FUNCS = {
    "sqrt": math.sqrt, "log10": math.log10, "log": math.log, "exp": math.exp,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "degrees": math.degrees, "radians": math.radians, "abs": abs, "min": min, "max": max, "round": round,
}
CONSTS = {"pi": math.pi}

TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "calc",
        "description": ("Exact arithmetic. Pass lines like 'name = expression'; later lines can use earlier names. "
                        "Functions: sqrt, log10, log, exp, sin, cos, tan, asin, acos, atan (radians), degrees, radians, "
                        "abs, min, max, round; constant pi."),
        "parameters": {
            "type": "object",
            "properties": {"expressions": {"type": "array", "items": {"type": "string"},
                                           "description": "e.g. [\"mag = 750/24\", \"field_deg = 68/mag\"]"}},
            "required": ["expressions"],
        },
    },
}

_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b, ast.Pow: lambda a, b: a ** b}


def _ev(node, env):
    if isinstance(node, ast.Expression):
        return _ev(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise ValueError(f"unknown name '{node.id}'")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _ev(node.operand, env)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _ev(node.left, env), _ev(node.right, env)
        if isinstance(node.op, ast.Pow) and abs(b) > 100:
            raise ValueError("exponent too large")
        return _BIN[type(node.op)](a, b)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
        return FUNCS[node.func.id](*[_ev(a, env) for a in node.args])
    raise ValueError(f"not allowed: {ast.dump(node)[:60]}")


def fmt(v):
    if isinstance(v, float):
        if v != 0 and (abs(v) >= 1e7 or abs(v) < 1e-4):
            return f"{v:.4g}"
        return f"{v:.6g}"
    return str(v)


def calc(expressions):
    """returns (text for the model, {name: value})"""
    if isinstance(expressions, str):
        expressions = [expressions]
    env = dict(FUNCS)
    env.update(CONSTS)
    out, vals = [], {}
    for i, line in enumerate(expressions[:40]):
        line = str(line).strip()
        name, _, expr = line.partition("=") if "=" in line else (f"r{i + 1}", "", line)
        name, expr = name.strip(), expr.strip()
        if not name.isidentifier():
            name, expr = f"r{i + 1}", line
        try:
            if len(expr) > 300:
                raise ValueError("expression too long")
            v = _ev(ast.parse(expr, mode="eval"), env)
            env[name] = vals[name] = v
            out.append(f"{name} = {fmt(v)}")
        except ZeroDivisionError:
            out.append(f"{name} = error: division by zero")
        except Exception as e:  # report, don't crash: the model can fix its expression
            out.append(f"{name} = error: {e}")
    return "\n".join(out), vals


if __name__ == "__main__":
    print(calc(["mag = 750/24", "field = 68/mag", "x = 2*atan(1)", "bad = __import__('os')", "z = 1/0"])[0])
