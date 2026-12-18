"""A slow, independent second checker for finished proofk certificates.

It is the analogue of AnTT's proved / reference kernel: it shares no code with `terms.py` or
`kernel.py`, re-evaluates every contract condition directly from the request, and separately
checks that the candidate proof trace is a faithful bottom-up evaluation of each condition.
Its whole purpose is redundancy: tests hold the fast kernel's verdict to this one on fixtures
and on generated requests, and `proofk verify --kernel both` runs both.

It imports only the standard library. Its rejection exception is `RefRejection`.
"""

from __future__ import annotations

from typing import Any


class RefRejection(Exception):
    """The certificate is not valid under the reference checker."""


def _kind(v: Any) -> str:
    if type(v) is int:
        return "int"
    if type(v) is bool:
        return "bool"
    if type(v) is str:
        return "str"
    return "other"


def _same(a: Any, b: Any) -> bool:
    """Type-aware equality for scalars and string tuples/lists (never float/None)."""
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        if not isinstance(a, (tuple, list)) or not isinstance(b, (tuple, list)):
            return False
        if len(a) != len(b):
            return False
        for x, y in zip(a, b):
            if _kind(x) != "str" or _kind(y) != "str" or x != y:
                return False
        return True
    ka, kb = _kind(a), _kind(b)
    if "other" in (ka, kb):
        raise RefRejection("non-scalar value")
    return ka == kb and a == b


def _eq(a: Any, b: Any) -> bool:
    return _same(a, b)


def _value_of(expr: Any, req: dict) -> Any:
    """Directly evaluate a wire condition against the request (no proof involved)."""
    if not isinstance(expr, list) or not expr:
        raise RefRejection("malformed condition")
    op = expr[0]
    if op == "lit":
        if len(expr) != 2:
            raise RefRejection("malformed literal")
        v = expr[1]
        if isinstance(v, list):
            if any(type(x) is not str for x in v):
                raise RefRejection("malformed list literal")
            return tuple(v)
        if _kind(v) == "other":
            raise RefRejection("malformed literal value")
        return v
    if op == "var":
        if len(expr) != 2 or type(expr[1]) is not str:
            raise RefRejection("malformed variable")
        if expr[1] not in req:
            raise RefRejection("unbound variable: %s" % expr[1])
        v = req[expr[1]]
        if _kind(v) == "other":
            raise RefRejection("non-scalar request value")
        return v
    if op == "not":
        if len(expr) != 2:
            raise RefRejection("malformed not")
        v = _value_of(expr[1], req)
        if _kind(v) != "bool":
            raise RefRejection("not expects bool")
        return not v
    if len(expr) != 3:
        raise RefRejection("malformed binary operator")
    a = _value_of(expr[1], req)
    b = _value_of(expr[2], req)
    if op in ("and", "or"):
        if _kind(a) != "bool" or _kind(b) != "bool":
            raise RefRejection("%s expects bool" % op)
        return (a and b) if op == "and" else (a or b)
    if op in ("add", "sub", "min", "max", "lt", "le", "gt", "ge"):
        if _kind(a) != "int" or _kind(b) != "int":
            raise RefRejection("%s expects ints" % op)
        if op == "add":
            return a + b
        if op == "sub":
            return a - b
        if op == "min":
            return a if a <= b else b
        if op == "max":
            return a if a >= b else b
        if op == "lt":
            return a < b
        if op == "le":
            return a <= b
        if op == "gt":
            return a > b
        return a >= b
    if op == "eq":
        if _kind(a) == "other" or _kind(b) == "other":
            raise RefRejection("eq expects scalars")
        return _eq(a, b)
    if op == "ne":
        if _kind(a) == "other" or _kind(b) == "other":
            raise RefRejection("ne expects scalars")
        return not _eq(a, b)
    if op == "in":
        if _kind(a) != "str":
            raise RefRejection("in expects a string on the left")
        if not isinstance(b, tuple) or any(type(x) is not str for x in b):
            raise RefRejection("in expects a list of strings")
        return a in b
    if op == "starts":
        if _kind(a) != "str" or _kind(b) != "str":
            raise RefRejection("starts expects strings")
        return a.startswith(b)
    raise RefRejection("unknown operator: %r" % (op,))


def _trace_value(expr: Any, node: Any, req: dict, steps: list[int]) -> Any:
    """Check that `node` is a faithful evaluation trace of `expr` and return its value."""
    steps[0] -= 1
    if steps[0] < 0:
        raise RefRejection("step limit")
    if not isinstance(node, dict):
        raise RefRejection("proof node is not an object")
    if node.get("op") != expr[0]:
        raise RefRejection("operator mismatch")
    if "v" not in node:
        raise RefRejection("node has no value")
    op = expr[0]
    if op == "lit":
        expected = _value_of(expr, req)
        if not _same(node["v"], expected):
            raise RefRejection("literal mismatch")
        return expected
    if op == "var":
        expected = _value_of(expr, req)
        if not _same(node["v"], expected):
            raise RefRejection("variable value mismatch")
        return expected
    a = _trace_value(expr[1], node.get("a"), req, steps)
    if op == "not":
        direct = _value_of(expr, req)
        if not _same(node["v"], direct):
            raise RefRejection("node value disagrees with the direct evaluation")
        if not _same(a, _value_of(expr[1], req)):
            raise RefRejection("child trace disagrees with the direct evaluation")
        return direct
    b = _trace_value(expr[2], node.get("b"), req, steps)
    direct = _value_of(expr, req)
    if not _same(node["v"], direct):
        raise RefRejection("node value disagrees with the direct evaluation")
    if not _same(a, _value_of(expr[1], req)) or not _same(b, _value_of(expr[2], req)):
        raise RefRejection("child trace disagrees with the direct evaluation")
    return direct


def _scalar_request(req: Any) -> dict:
    if not isinstance(req, dict):
        raise RefRejection("request is not an object")
    for k, v in req.items():
        if type(k) is not str or _kind(v) == "other":
            raise RefRejection("request must map strings to int/bool/str")
    return req


def _guards(contract: Any) -> tuple[list[dict], str]:
    if not isinstance(contract, dict) or type(contract.get("guards")) is not list:
        raise RefRejection("contract has no guards")
    builtins = contract.get("builtins", "stake")
    if builtins not in ("stake", "none"):
        raise RefRejection("contract has unknown built-ins")
    out: list[dict] = []
    ids: set[str] = set()
    for g in contract["guards"]:
        if not isinstance(g, dict):
            raise RefRejection("guard is not an object")
        gid = g.get("id")
        if type(gid) is not str or gid in ids:
            raise RefRejection("bad or duplicate guard id")
        if g.get("kind") not in ("guard", "cap"):
            raise RefRejection("bad guard kind")
        if type(g.get("waivable")) is not bool:
            raise RefRejection("bad waivable flag")
        if g["kind"] == "cap" and g["waivable"]:
            raise RefRejection("a cap is not waivable")
        ids.add(gid)
        out.append(g)
    return out, builtins


def _builtin_ok(req: dict, builtins: str = "stake") -> str | None:
    if builtins == "none":
        return None
    stake = req.get("stake_micros")
    if _kind(stake) != "int" or stake <= 0:
        return "stake"
    cap = req.get("approved_cap_micros")
    if _kind(cap) != "int" or cap < 0 or stake > cap:
        return "approved_cap"
    return None


def _waived(guard: dict, req: dict) -> bool:
    return guard["waivable"] and req.get("waiver_" + guard["id"]) is True


def judge_ref(contract: Any, request: Any, proof: Any) -> dict:
    """Reference verdict for a finished proof; raises RefRejection when invalid."""
    guards, builtins = _guards(contract)
    req = _scalar_request(request)
    if not isinstance(proof, dict) or not isinstance(proof.get("claim"), dict):
        raise RefRejection("proof has no claim")
    claim = proof["claim"]
    kind = claim.get("kind")

    if kind == "allow":
        blocker = _builtin_ok(req, builtins)
        if blocker is not None:
            raise RefRejection("built-in %s fails" % blocker)
        entries = proof.get("guards")
        if not isinstance(entries, list):
            raise RefRejection("allow proof has no guards list")
        seen: dict[str, dict] = {}
        for e in entries:
            if not isinstance(e, dict) or type(e.get("id")) is not str or e["id"] in seen:
                raise RefRejection("bad guard proof entry")
            if type(e.get("waived")) is not bool:
                raise RefRejection("bad waived flag")
            seen[e["id"]] = e
        if set(seen) != {g["id"] for g in guards}:
            raise RefRejection("allow proof does not cover the contract's guards")
        steps = [50_000]
        for g in guards:
            e = seen[g["id"]]
            value = _value_of(g.get("expr"), req)
            if _kind(value) != "bool":
                raise RefRejection("guard is not boolean")
            trace = _trace_value(g.get("expr"), e.get("node"), req, steps)
            if not _eq(trace, value):
                raise RefRejection("trace disagrees with direct evaluation")
            if e["waived"]:
                if not g["waivable"]:
                    raise RefRejection("guard is not waivable")
                if req.get("waiver_" + g["id"]) is not True:
                    raise RefRejection("waiver not authorised")
            elif value is not True:
                raise RefRejection("guard does not hold")
        return {"verdict": "allow", "stake_micros": req["stake_micros"]} if builtins == "stake" else {"verdict": "allow"}

    if kind == "refuse":
        blk = claim.get("blocker")
        if not isinstance(blk, dict):
            raise RefRejection("refuse claim has no blocker")
        builtin = blk.get("builtin")
        gid = blk.get("id")
        if builtin is not None and gid is not None:
            raise RefRejection("ambiguous blocker")
        if builtin is not None:
            if builtins != "stake":
                raise RefRejection("contract has no built-ins for a blocker")
            if builtin not in ("stake", "approved_cap"):
                raise RefRejection("unknown built-in blocker")
            if _builtin_ok(req, builtins) is None:
                raise RefRejection("built-in does not block")
            return {"verdict": "refuse", "blocker": {"builtin": builtin}, "reason": "built-in " + builtin}
        if type(gid) is not str:
            raise RefRejection("bad blocker")
        guard = next((g for g in guards if g["id"] == gid), None)
        if guard is None:
            raise RefRejection("blocker names no guard")
        value = _value_of(guard.get("expr"), req)
        if _kind(value) != "bool" or value is not False:
            raise RefRejection("blocker guard does not fail")
        steps = [50_000]
        _trace_value(guard.get("expr"), proof.get("node"), req, steps)
        if _waived(guard, req):
            raise RefRejection("blocker guard is validly waived")
        return {"verdict": "refuse", "blocker": {"id": gid}, "reason": guard["reason"]}

    raise RefRejection("unknown claim kind")
