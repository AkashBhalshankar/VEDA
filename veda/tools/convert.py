"""Unit converter and a safe calculator, understood from plain sentences. No eval: only arithmetic is evaluated."""

from __future__ import annotations

import ast
import math
import operator
import re

_I = re.IGNORECASE

# unit -> (dimension, factor to the dimension's base unit)
_UNITS: dict[str, tuple[str, float]] = {}


def _add(dim: str, base_factor: float, *names: str) -> None:
    for n in names:
        _UNITS[n] = (dim, base_factor)


# length (base: metre)
_add("length", 0.001, "mm", "millimeter", "millimeters", "millimetre", "millimetres")
_add("length", 0.01, "cm", "centimeter", "centimeters", "centimetre", "centimetres")
_add("length", 1, "m", "meter", "meters", "metre", "metres")
_add("length", 1000, "km", "kms", "kilometer", "kilometers", "kilometre", "kilometres")
_add("length", 0.0254, "in", "inch", "inches")
_add("length", 0.3048, "ft", "foot", "feet")
_add("length", 0.9144, "yd", "yard", "yards")
_add("length", 1609.344, "mi", "mile", "miles")
# mass (base: gram)
_add("mass", 0.001, "mg", "milligram", "milligrams")
_add("mass", 1, "g", "gram", "grams")
_add("mass", 1000, "kg", "kgs", "kilogram", "kilograms", "kilo", "kilos")
_add("mass", 453.59237, "lb", "lbs", "pound", "pounds")
_add("mass", 28.349523, "oz", "ounce", "ounces")
_add("mass", 1_000_000, "tonne", "tonnes", "ton", "tons")
# volume (base: litre)
_add("volume", 0.001, "ml", "milliliter", "milliliters", "millilitre", "millilitres")
_add("volume", 1, "l", "liter", "liters", "litre", "litres")
_add("volume", 3.785411784, "gal", "gallon", "gallons")
_add("volume", 0.2365882365, "cup", "cups")
_add("volume", 0.01478676478, "tbsp", "tablespoon", "tablespoons")
_add("volume", 0.00492892159, "tsp", "teaspoon", "teaspoons")
# data (base: byte, 1024-based like Windows)
_add("data", 1, "b", "byte", "bytes")
_add("data", 1024, "kb", "kilobyte", "kilobytes")
_add("data", 1024**2, "mb", "megabyte", "megabytes")
_add("data", 1024**3, "gb", "gigabyte", "gigabytes")
_add("data", 1024**4, "tb", "terabyte", "terabytes")
# time (base: second)
_add("time", 0.001, "ms", "millisecond", "milliseconds")
_add("time", 1, "s", "sec", "secs", "second", "seconds")
_add("time", 60, "min", "mins", "minute", "minutes")
_add("time", 3600, "h", "hr", "hrs", "hour", "hours")
_add("time", 86400, "day", "days")
_add("time", 604800, "week", "weeks")
# speed (base: m/s)
_add("speed", 1, "m/s", "mps")
_add("speed", 1 / 3.6, "km/h", "kmh", "kph", "kmph")
_add("speed", 0.44704, "mph")
_add("speed", 0.514444, "knot", "knots", "kn")
# area (base: square metre)
_add("area", 1, "sqm", "m2", "m²")
_add("area", 0.09290304, "sqft", "ft2", "ft²")
_add("area", 4046.8564224, "acre", "acres")
_add("area", 10000, "hectare", "hectares", "ha")
_TEMPS = {"c": "c", "celsius": "c", "centigrade": "c", "f": "f", "fahrenheit": "f", "k": "k", "kelvin": "k"}

_NUM = r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+"
_UNIT = r"[a-z°²/]+(?: per hour)?"
_CONV = re.compile(rf"(?P<n>{_NUM})\s*(?:degrees?\s+|°\s*)?(?P<a>{_UNIT})\s+(?:to|in|into|as|=)\s+(?:degrees?\s+|°\s*)?"
                   rf"(?P<b>{_UNIT})", _I)
_HOWMANY = re.compile(rf"how many\s+(?P<b>{_UNIT})\s+(?:are |is |in |per )+(?:a |an |one |1 )?(?:(?P<n>{_NUM})\s*)?"
                      rf"(?P<a>{_UNIT})", _I)
_ALIASES = {"miles per hour": "mph", "kilometers per hour": "km/h", "kilometres per hour": "km/h",
            "km per hour": "km/h", "meters per second": "m/s", "square meters": "sqm", "square feet": "sqft",
            "square metres": "sqm", "per hour": "km/h"}


def _unit(token: str) -> tuple[str, str, float] | None:
    t = re.sub(r"\s+", " ", token.lower().strip().strip("."))
    t = _ALIASES.get(t, t).replace("°", "")
    if t in _TEMPS:
        return "temp", _TEMPS[t], 1.0
    if t in _UNITS:
        dim, factor = _UNITS[t]
        return dim, t, factor
    return None


def _temp(value: float, a: str, b: str) -> float:
    c = value if a == "c" else (value - 32) * 5 / 9 if a == "f" else value - 273.15
    return c if b == "c" else c * 9 / 5 + 32 if b == "f" else c + 273.15


def parse_conversion(text: str) -> tuple[float, str, str] | None:
    """(number, from-unit, to-unit) when the sentence asks for a unit conversion we know."""
    m = _CONV.search(text)
    if m:
        n, a, b = m.group("n"), m.group("a"), m.group("b")
    else:
        m = _HOWMANY.search(text)
        if not m:
            return None
        n, a, b = m.group("n") or "1", m.group("a"), m.group("b")
    ua, ub = _unit(a), _unit(b)
    if not ua or not ub or ua[0] != ub[0]:
        return None
    return float(n.replace(",", "")), a, b


def fmt(x: float) -> str:
    if x == 0:
        return "0"
    if abs(x) >= 1e9 or abs(x) < 1e-4:
        return f"{x:.4g}"
    text = f"{x:,.4f}".rstrip("0").rstrip(".") if abs(x) < 100 else f"{x:,.2f}".rstrip("0").rstrip(".")
    return text


def convert(text: str) -> str | None:
    parsed = parse_conversion(text)
    if parsed is None:
        return None
    value, a, b = parsed
    (dim, ka, fa), (_, kb, fb) = _unit(a), _unit(b)  # type: ignore[misc]
    result = _temp(value, ka, kb) if dim == "temp" else value * fa / fb
    names = {"c": "°C", "f": "°F", "k": " K"}
    left = f"{fmt(value)}{names[ka]}" if dim == "temp" else f"{fmt(value)} {a.strip()}"
    right = f"{fmt(result)}{names[kb]}" if dim == "temp" else f"{fmt(result)} {b.strip()}"
    return f"{left} is {right}."


# ---- calculator ---------------------------------------------------------------------------------

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg,
        ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round, "sin": math.sin, "cos": math.cos, "tan": math.tan,
          "log": math.log10, "ln": math.log, "floor": math.floor, "ceil": math.ceil}
_CONSTS = {"pi": math.pi, "e": math.e}
_WORDS = [
    (r"\bto the power of\b|\braised to\b", "**"), (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
    (r"\bsquare root of\b", "sqrt"), (r"\bplus\b|\badd(ed to)?\b", "+"), (r"\bminus\b|\bsubtract(ed by)?\b", "-"),
    (r"\bmultiplied by\b|\btimes\b|\bmultiply\b", "*"), (r"\bdivided by\b|\bover\b|\bdivide by\b", "/"),
    (r"\bmod(ulo)?\b", "%%"), (r"(?<=\d)\s*x\s*(?=\d)", "*"), (r"×", "*"), (r"÷", "/"),
]
_LEAD = re.compile(r"^\W*(please\s+)?(can you\s+)?(calculate|compute|work out|evaluate|solve|what is|what's|whats|"
                   r"how much is|equals?)\b\s*", _I)


def _walk(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _walk(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _walk(node.left), _walk(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_walk(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS
            and len(node.args) == 1 and not node.keywords):
        return _FUNCS[node.func.id](_walk(node.args[0]))
    raise ValueError("not arithmetic")


def to_expression(text: str) -> str | None:
    """Turn 'what is 15 percent of 2400' / 'twelve plus 3' style text into a Python arithmetic expression."""
    body = _LEAD.sub("", text.strip().rstrip("?=. ")).lower().replace(",", "")
    body = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)\s*of\s*", r"(\1/100)*", body)
    for pattern, repl in _WORDS:
        body = re.sub(pattern, f" {repl} " if repl not in ("**2", "**3") else repl, body)
    body = body.replace("%%", "%")
    body = re.sub(r"\bsqrt\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", body)
    body = re.sub(r"\s+", " ", body).strip()
    body = re.sub(r"(\d)\s*\(", r"\1*(", body)
    if not body or not re.search(r"\d", body) or re.search(r"[^0-9a-z+\-*/%().\s]", body):
        return None
    return body


def calculate(text: str) -> str | None:
    """The answer sentence, or None when the text is not plain arithmetic (so another handler can take it)."""
    expr = to_expression(text)
    if expr is None:
        return None
    try:
        value = _walk(ast.parse(expr, mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError):
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    shown = fmt(float(value)) if not float(value).is_integer() else f"{int(value):,}"
    return f"{shown}"
