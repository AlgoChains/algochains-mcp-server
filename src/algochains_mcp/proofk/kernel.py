"""The proof kernel: a small, pure, fail-closed rechecker of a finished proof.

It is the trusted base of a SportKings contract verdict, in the shape of AnTT's `antt-judge`:
it knows terms, requests and a proof trace; it does no I/O, keeps no global state, reads no
environment and never raises anything but `KernelError` for a malformed or false proof.
Anything unexpected is a refused proof (fail closed).

What it checks
--------------
A contract is a named list of guards and caps, each a condition over the request:

    {"name": "...", "description": "...", "builtins": "stake" | "none",
     "guards": [{"id": "venue_scope", "kind": "guard", "reason": "...",
                 "waivable": false, "expr": ["in", ["var", "venue"], ["lit", [...]]]}, ...]}

`builtins` defaults to `"stake"` (the order-size built-ins below); `"none"` is for contracts
that are not about an order size.

A request is a flat map from name to int, bool or str. Money is integer micro-dollars.

A proof is

    {"claim": {"kind": "allow"} | {"kind": "refuse", "blocker": {"id": ID} | {"builtin": "stake"|"approved_cap"}},
     "guards": [{"id": ID, "node": NODE, "waived": false}, ...]   # allow
     "node": NODE}                                                # refuse by guard

A NODE mirrors one contract expression, bottom-up, each node carrying its claimed value `v`:

    {"op": "lit", "v": VALUE}
    {"op": "var", "v": VALUE}
    {"op": "not", "a": NODE, "v": VALUE}
    {"op": "lt", "a": NODE, "b": NODE, "v": VALUE}        # any binary operator likewise

The kernel walks each contract expression and its candidate node together, requiring the same
operator at every step, binding leaves to the request / contract literal (never to the
candidate's own claim), applying its own `apply_op` rule and comparing the result with the
node's `v`. It then enforces, independently of the contract text:

* an allow needs an integer `stake_micros > 0`, an integer `approved_cap_micros >= 0`, and
  `stake_micros <= approved_cap_micros` (the approved stake is a ceiling);
* every guard holds (`node` evaluates to `True`), unless it is marked `waivable` in the
  contract, its `waived` flag is `True`, and the request says `waiver_<id> is True`;
* a cap (`kind: "cap"`) is never waivable;
* a refusal must name a genuine blocker: a guard whose condition evaluates to `False` and is
  not validly waived, or the stake / approved-ceiling built-in failing.
"""

from __future__ import annotations

from typing import Any

from .terms import KernelError, apply_op, check_expr_shape, is_bool, is_int, is_scalar, is_str, value_eq

KERNEL_VERSION = "proofk-kernel-1"
STAKE_VAR = "stake_micros"
APPROVED_CAP_VAR = "approved_cap_micros"
WAIVER_PREFIX = "waiver_"
MAX_STEPS = 50_000


def _tick(budget: list[int]) -> None:
    budget[0] -= 1
    if budget[0] < 0:
        raise KernelError("step limit reached")


def check_node(expr: list, node: Any, request: dict, budget: list[int]) -> Any:
    """Walk one contract expression and its candidate proof node; return the bound value."""
    _tick(budget)
    if not isinstance(node, dict):
        raise KernelError("proof node is not an object")
    op = expr[0]
    if node.get("op") != op:
        raise KernelError("node operator does not match the contract expression")
    if "v" not in node:
        raise KernelError("node carries no value")

    if op == "lit":
        expected = expr[1]
        if not value_eq(node["v"], expected):
            raise KernelError("literal node value does not match the contract literal")
        return expected
    if op == "var":
        name = expr[1]
        if name not in request:
            raise KernelError("variable is not bound: %s" % name)
        actual = request[name]
        if not value_eq(node["v"], actual):
            raise KernelError("variable node value does not match the request: %s" % name)
        return actual
    if op == "not":
        a = check_node(expr[1], node.get("a"), request, budget)
        value = apply_op("not", a)
        if not value_eq(node["v"], value):
            raise KernelError("node value is wrong at %s" % op)
        return value

    a = check_node(expr[1], node.get("a"), request, budget)
    b = check_node(expr[2], node.get("b"), request, budget)
    value = apply_op(op, a, b)
    if not value_eq(node["v"], value):
        raise KernelError("node value is wrong at %s" % op)
    return value


def _check_contract(contract: Any) -> tuple[list[dict], str]:
    if not isinstance(contract, dict):
        raise KernelError("contract is not an object")
    if not is_str(contract.get("name")) or not contract["name"]:
        raise KernelError("contract has no name")
    builtins = contract.get("builtins", "stake")
    if builtins not in ("stake", "none"):
        raise KernelError("contract has unknown builtins: %r" % (builtins,))
    guards = contract.get("guards")
    if not isinstance(guards, list):
        raise KernelError("contract has no guard list")
    seen: set[str] = set()
    for g in guards:
        if not isinstance(g, dict):
            raise KernelError("guard is not an object")
        gid = g.get("id")
        if not is_str(gid) or not gid:
            raise KernelError("guard has no id")
        if gid in seen:
            raise KernelError("duplicate guard id: %s" % gid)
        seen.add(gid)
        if g.get("kind") not in ("guard", "cap"):
            raise KernelError("guard %s has unknown kind" % gid)
        if not is_bool(g.get("waivable")):
            raise KernelError("guard %s: waivable must be a boolean" % gid)
        if g["kind"] == "cap" and g["waivable"]:
            raise KernelError("cap %s may not be waivable" % gid)
        if not is_str(g.get("reason")):
            raise KernelError("guard %s has no reason" % gid)
        check_expr_shape(g.get("expr"), "guard " + gid)
    return guards, builtins


def _check_request(request: Any) -> dict:
    if not isinstance(request, dict):
        raise KernelError("request is not an object")
    for k, v in request.items():
        if not is_str(k) or not k:
            raise KernelError("request key is not a string")
        if not is_scalar(v):
            raise KernelError("request value of %s is not int/bool/str" % k)
    return request


def _builtin_problem(request: dict, builtins: str = "stake") -> str | None:
    """Which unconditional built-in fails (if any): 'stake', 'approved_cap', or None."""
    if builtins == "none":
        return None
    stake = request.get(STAKE_VAR)
    if not is_int(stake) or stake <= 0:
        return "stake"
    cap = request.get(APPROVED_CAP_VAR)
    if not is_int(cap) or cap < 0 or stake > cap:
        return "approved_cap"
    return None


def _waiver_authorized(guard: dict, request: dict) -> bool:
    return bool(guard.get("waivable")) and request.get(WAIVER_PREFIX + guard["id"]) is True


def _judge_allow(contract_guards: list[dict], builtins: str, request: dict, proof: dict, budget: list[int]) -> dict:
    problem = _builtin_problem(request, builtins)
    if problem is not None:
        raise KernelError("allow proof fails the built-in %s check" % problem)
    entries = proof.get("guards")
    if not isinstance(entries, list):
        raise KernelError("allow proof has no guards list")
    by_id: dict[str, dict] = {}
    for e in entries:
        if not isinstance(e, dict):
            raise KernelError("guard proof entry is not an object")
        gid = e.get("id")
        if not is_str(gid) or gid in by_id:
            raise KernelError("guard proof entry has a bad or duplicate id")
        if not is_bool(e.get("waived")):
            raise KernelError("guard proof entry %s: waived must be a boolean" % gid)
        by_id[gid] = e
    if len(by_id) != len(contract_guards):
        raise KernelError("allow proof does not cover every guard")
    for g in contract_guards:
        gid = g["id"]
        entry = by_id.get(gid)
        if entry is None:
            raise KernelError("allow proof is missing guard %s" % gid)
        value = check_node(g["expr"], entry.get("node"), request, budget)
        if not is_bool(value):
            raise KernelError("guard %s is not a boolean condition" % gid)
        if entry["waived"]:
            if not g["waivable"]:
                raise KernelError("guard %s is not waivable" % gid)
            if request.get(WAIVER_PREFIX + gid) is not True:
                raise KernelError("waiver of %s is not authorised by the request" % gid)
        elif value is not True:
            raise KernelError("guard %s does not hold" % gid)
    return {"verdict": "allow", "stake_micros": request[STAKE_VAR]} if builtins == "stake" else {"verdict": "allow"}


def _judge_refuse(contract_guards: list[dict], builtins: str, request: dict, proof: dict, budget: list[int]) -> dict:
    blocker = proof.get("claim", {}).get("blocker")
    if not isinstance(blocker, dict):
        raise KernelError("refuse claim has no blocker")
    builtin = blocker.get("builtin")
    gid = blocker.get("id")
    if builtin is not None and gid is not None:
        raise KernelError("refuse blocker names both a guard and a built-in")
    if builtin is not None:
        if builtins != "stake":
            raise KernelError("contract has no built-ins for a blocker")
        if builtin not in ("stake", "approved_cap"):
            raise KernelError("unknown built-in blocker: %r" % (builtin,))
        problem = _builtin_problem(request, builtins)
        if problem is None:
            raise KernelError("built-in blocker %s does not block" % builtin)
        return {"verdict": "refuse", "blocker": {"builtin": builtin}, "reason": "built-in " + problem}
    if not is_str(gid):
        raise KernelError("unknown refuse blocker")
    guard = next((g for g in contract_guards if g["id"] == gid), None)
    if guard is None:
        raise KernelError("refuse blocker names no guard: %s" % gid)
    value = check_node(guard["expr"], proof.get("node"), request, budget)
    if not is_bool(value):
        raise KernelError("guard %s is not a boolean condition" % gid)
    if value is not False:
        raise KernelError("blocker guard %s does not fail" % gid)
    if _waiver_authorized(guard, request):
        raise KernelError("blocker guard %s is validly waived" % gid)
    return {"verdict": "refuse", "blocker": {"id": gid}, "reason": guard["reason"]}


def judge(contract: Any, request: Any, proof: Any) -> dict:
    """Recheck a finished proof. Returns the verdict; raises KernelError when it is not valid."""
    budget = [MAX_STEPS]
    guards, builtins = _check_contract(contract)
    _check_request(request)
    if not isinstance(proof, dict):
        raise KernelError("proof is not an object")
    claim = proof.get("claim")
    if not isinstance(claim, dict):
        raise KernelError("proof has no claim")
    kind = claim.get("kind")
    if kind == "allow":
        return _judge_allow(guards, builtins, request, proof, budget)
    if kind == "refuse":
        return _judge_refuse(guards, builtins, request, proof, budget)
    raise KernelError("unknown claim kind: %r" % (kind,))
