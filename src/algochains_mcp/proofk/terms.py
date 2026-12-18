"""Values, condition terms and the exact evaluation rules of the proof kernel.

The kernel (`kernel.py`) walks a candidate proof against a compiled contract condition and
calls `apply_op` for every node; the elaborator (`elab.py`) uses the same rules to build a
candidate. The independent reference checker (`reference.py`) imports nothing from here.

Terms are wire-shaped lists (JSON-safe):

    ["lit", VALUE]              VALUE is int, bool, str or list[str]
    ["var", NAME]               NAME is a request key
    ["add"|"sub"|"min"|"max", A, B]
    ["lt"|"le"|"gt"|"ge", A, B]
    ["eq"|"ne", A, B]
    ["in", A, B]                A str, B list[str]
    ["starts", A, B]            both str
    ["and"|"or", A, B]
    ["not", A]

There are no floats anywhere: money is an exact integer number of micro-dollars ($1 =
1_000_000), probabilities and edges are exact integers in their own micro-units. That keeps
judgement deterministic on every host (no rounding, no NaN, no platform libm).
"""

from __future__ import annotations

from typing import Any


class KernelError(Exception):
    """The proof, contract or request is not well formed under the kernel's rules."""


UNARY_OPS = frozenset({"not"})
BINARY_OPS = frozenset(
    {"add", "sub", "min", "max", "lt", "le", "gt", "ge", "eq", "ne", "in", "starts", "and", "or"}
)
ALL_OPS = frozenset({"lit", "var"}) | UNARY_OPS | BINARY_OPS

ARITH_OPS = frozenset({"add", "sub", "min", "max"})
ORDER_OPS = frozenset({"lt", "le", "gt", "ge"})
BOOL_OPS = frozenset({"and", "or", "not"})


def is_int(v: Any) -> bool:
    """True only for a genuine integer (`bool` is not an integer here)."""
    return type(v) is int


def is_bool(v: Any) -> bool:
    return type(v) is bool


def is_str(v: Any) -> bool:
    return type(v) is str


def is_scalar(v: Any) -> bool:
    """A request value: int, bool or str (nothing else enters the kernel)."""
    return type(v) in (int, bool, str)


def value_eq(a: Any, b: Any) -> bool:
    """Type-aware equality: `True` is not `1`, `1` is not `"1"`, lists compare elementwise."""
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(value_eq(x, y) for x, y in zip(a, b))
    return a == b


def _int(v: Any, op: str) -> int:
    if not is_int(v):
        raise KernelError("%s expects an integer, got %s" % (op, type(v).__name__))
    return v


def _bool(v: Any, op: str) -> bool:
    if not is_bool(v):
        raise KernelError("%s expects a boolean, got %s" % (op, type(v).__name__))
    return v


def _str(v: Any, op: str) -> str:
    if not is_str(v):
        raise KernelError("%s expects a string, got %s" % (op, type(v).__name__))
    return v


def apply_op(op: str, *args: Any) -> Any:
    """The kernel's one rule table: total on well-typed arguments, else KernelError."""
    if op == "add":
        return _int(args[0], op) + _int(args[1], op)
    if op == "sub":
        return _int(args[0], op) - _int(args[1], op)
    if op == "min":
        return min(_int(args[0], op), _int(args[1], op))
    if op == "max":
        return max(_int(args[0], op), _int(args[1], op))
    if op in ORDER_OPS:
        a, b = _int(args[0], op), _int(args[1], op)
        return {"lt": a < b, "le": a <= b, "gt": a > b, "ge": a >= b}[op]
    if op == "eq":
        a, b = args
        if not (is_scalar(a) and is_scalar(b)):
            raise KernelError("eq expects scalars")
        return value_eq(a, b)
    if op == "ne":
        a, b = args
        if not (is_scalar(a) and is_scalar(b)):
            raise KernelError("ne expects scalars")
        return not value_eq(a, b)
    if op == "in":
        a, b = args
        s = _str(a, op)
        if isinstance(b, (list, tuple)):
            items = list(b)
        else:
            raise KernelError("in expects a list on the right")
        for x in items:
            if not is_str(x):
                raise KernelError("in expects a list of strings")
        return any(s == x for x in items)
    if op == "starts":
        return _str(args[0], op).startswith(_str(args[1], op))
    if op == "and":
        return _bool(args[0], op) and _bool(args[1], op)
    if op == "or":
        return _bool(args[0], op) or _bool(args[1], op)
    if op == "not":
        return not _bool(args[0], op)
    raise KernelError("unknown operator: %r" % (op,))


def check_expr_shape(expr: Any, where: str = "expression") -> None:
    """Shallow structural check of a compiled wire expression (not its values)."""
    if not isinstance(expr, list) or not expr or not is_str(expr[0]):
        raise KernelError("%s is not a term" % where)
    op = expr[0]
    if op not in ALL_OPS:
        raise KernelError("%s has unknown operator %r" % (where, op))
    if op == "lit":
        if len(expr) != 2:
            raise KernelError("literal term has wrong arity")
        v = expr[1]
        if isinstance(v, list):
            if not all(is_str(x) for x in v):
                raise KernelError("list literal must hold strings")
        elif not is_scalar(v):
            raise KernelError("literal must be int, bool, str or list of str")
        return
    if op == "var":
        if len(expr) != 2 or not is_str(expr[1]) or not expr[1]:
            raise KernelError("variable term has wrong shape")
        return
    if op in UNARY_OPS:
        if len(expr) != 2:
            raise KernelError("%s takes one argument" % op)
        check_expr_shape(expr[1], where)
        return
    if len(expr) != 3:
        raise KernelError("%s takes two arguments" % op)
    check_expr_shape(expr[1], where)
    check_expr_shape(expr[2], where)
