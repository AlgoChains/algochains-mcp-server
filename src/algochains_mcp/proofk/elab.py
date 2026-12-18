"""The elaborator front end: contract text, requests and candidate certificates.

Untrusted, in the same sense as AnTT's elaborator: it is trusted for what a text means (the
contract it compiles and the request it reads) and not for the verdict. It compiles a `.skc`
contract text into a wire contract, turns a request into exact integers, and builds a
bottom-up proof trace for either claim (`allow` or `refuse`); the kernel (`kernel.py`) is what
decides whether that trace checks.

Contract language (`.skc`, one directive per line, `#` comments, money as `$12.5`):

    contract ai-auto
    description "AI auto lane (OWNER-2026-11-22-AI-AUTO)"
    builtins stake
    guard venue_scope "venue is Polymarket US or Kalshi" : venue in ["polymarket_us", "kalshi"]
    guard min_edge "minimum edge not met" waivable : edge_micros >= min_edge_micros
    cap order_cap "above the $10 an order cap" : stake_micros <= $10

`builtins` defaults to `stake` (the stake / approved-ceiling built-ins); `builtins none` is
for contracts that are not about an order size.

Expressions are exact integers, booleans and strings (no floats): `+ - min max`, comparisons
`< <= > >= = != in`, boolean `and or not`, `starts(a, b)`, parentheses, list literals of
strings. A guard id is `[A-Za-z_][A-Za-z0-9_]*`; a `waivable` guard may be skipped when the
request says `waiver_<id> is true`; a `cap` is never waivable.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping

from . import kernel, terms
from .reference import RefRejection, judge_ref
from .terms import KernelError, is_bool, is_int, is_str, is_scalar
from .wire import WireError, digest_obj

MICRO = 1_000_000


class ElabError(Exception):
    """The contract text, request or requested certificate cannot be elaborated."""


@dataclass(frozen=True)
class CompiledContract:
    name: str
    description: str
    guards: tuple[dict, ...]
    source: str
    builtins: str = "stake"

    def wire(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "builtins": self.builtins,
            "guards": [dict(g) for g in self.guards],
        }

    def digest(self) -> str:
        return digest_obj(self.wire())


# --------------------------------------------------------------------- exact money helpers

def dollars_to_micros(value: Any) -> int:
    """Exact micro-dollars from a dollar amount (`$` text, int, float or Decimal).

    Rounds half up at the 6th decimal place; refuses booleans, NaN and infinity. Floats are
    read via their shortest decimal spelling (`str(value)`), never via binary arithmetic.
    """
    if isinstance(value, bool) or value is None:
        raise ElabError("cannot read a dollar amount from %r" % (value,))
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("$"):
            text = text[1:]
    else:
        text = str(value)
    try:
        dec = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ElabError("not a dollar amount: %r" % (value,))
    if not dec.is_finite():
        raise ElabError("not a finite dollar amount: %r" % (value,))
    micros = (dec * MICRO).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(micros)


def _money_literal(text: str) -> int:
    if "." in text:
        whole, frac = text.split(".", 1)
        if len(frac) > 6:
            raise ElabError("money literal has more than 6 decimal places: $%s" % text)
        return int(whole) * MICRO + int(frac.ljust(6, "0"))
    return int(text) * MICRO


# --------------------------------------------------------------------- expression parser

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<str>"(?:[^"\\]|\\.)*")
    | (?P<money>\$\d+(?:\.\d+)?)
    | (?P<int>\d+)
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<op><=|>=|!=|[<>()\[\],+\-=])
    """,
    re.VERBOSE,
)

_KEYWORDS = frozenset({"and", "or", "not", "in", "true", "false"})
_FUNCS = frozenset({"starts", "min", "max"})
_CMP = {"<": "lt", "<=": "le", ">": "gt", ">=": "ge", "=": "eq", "!=": "ne"}


def _tokenize(text: str, where: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m:
            raise ElabError("%s: unexpected character %r at %d" % (where, text[pos], pos))
        kind = m.lastgroup
        tok = m.group()
        pos = m.end()
        if kind == "ws":
            continue
        tokens.append((kind, tok))
    return tokens


class _ExprParser:
    def __init__(self, tokens: list[tuple[str, str]], where: str):
        self.toks = tokens
        self.i = 0
        self.where = where

    def _peek(self) -> tuple[str, str] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _next(self) -> tuple[str, str]:
        t = self._peek()
        if t is None:
            raise ElabError("%s: expression ends early" % self.where)
        self.i += 1
        return t

    def _is(self, kind: str, text: str | None = None) -> bool:
        t = self._peek()
        if t is None or t[0] != kind:
            return False
        return text is None or t[1] == text

    def _expect(self, kind: str, text: str | None = None) -> tuple[str, str]:
        t = self._peek()
        if t is None or t[0] != kind or (text is not None and t[1] != text):
            raise ElabError("%s: expected %s%s, found %r" % (self.where, kind, (" " + text) if text else "", t))
        return self._next()

    def parse(self) -> list:
        expr = self._or()
        if self._peek() is not None:
            raise ElabError("%s: trailing tokens after expression: %r" % (self.where, self._peek()))
        return expr

    def _or(self) -> list:
        left = self._and()
        while self._is("name", "or"):
            self._next()
            left = ["or", left, self._and()]
        return left

    def _and(self) -> list:
        left = self._unary()
        while self._is("name", "and"):
            self._next()
            left = ["and", left, self._unary()]
        return left

    def _unary(self) -> list:
        if self._is("name", "not"):
            self._next()
            return ["not", self._unary()]
        return self._cmp()

    def _cmp(self) -> list:
        left = self._add()
        t = self._peek()
        if t is None:
            return left
        if t[0] == "op" and t[1] in _CMP:
            self._next()
            return [_CMP[t[1]], left, self._add()]
        if t == ("name", "in"):
            self._next()
            return ["in", left, self._add()]
        return left

    def _add(self) -> list:
        left = self._atom()
        while self._peek() in (("op", "+"), ("op", "-")):
            op = self._next()[1]
            right = self._atom()
            left = ["add" if op == "+" else "sub", left, right]
        return left

    def _atom(self) -> list:
        t = self._peek()
        if t is None:
            raise ElabError("%s: expected a term" % self.where)
        kind, text = t
        if kind == "str":
            self._next()
            try:
                return ["lit", json.loads(text)]
            except ValueError:
                raise ElabError("%s: bad string literal %s" % (self.where, text))
        if kind == "int":
            self._next()
            return ["lit", int(text)]
        if kind == "money":
            self._next()
            return ["lit", _money_literal(text[1:])]
        if kind == "op" and text == "(":
            self._next()
            expr = self._or()
            self._expect("op", ")")
            return expr
        if kind == "op" and text == "-":
            self._next()
            inner = self._atom()
            if inner[0] != "lit" or not is_int(inner[1]):
                raise ElabError("%s: unary minus applies only to an integer or money literal" % self.where)
            return ["lit", -inner[1]]
        if kind == "op" and text == "[":
            self._next()
            items: list[str] = []
            if self._is("op", "]"):
                self._next()
            else:
                while True:
                    k, s = self._expect("str")
                    items.append(json.loads(s))
                    if self._is("op", ","):
                        self._next()
                        continue
                    self._expect("op", "]")
                    break
            return ["lit", items]
        if kind == "name":
            if self._is("name", "true") or self._is("name", "false"):
                self._next()
                return ["lit", text == "true"]
            if self.i + 1 < len(self.toks) and self.toks[self.i + 1] == ("op", "("):
                if text not in _FUNCS:
                    raise ElabError("%s: unknown function %r" % (self.where, text))
                self._next()
                self._next()
                first = self._or()
                self._expect("op", ",")
                second = self._or()
                self._expect("op", ")")
                return [text, first, second]
            if text in _KEYWORDS:
                raise ElabError("%s: keyword %r cannot be a variable" % (self.where, text))
            self._next()
            return ["var", text]
        raise ElabError("%s: unexpected token %r" % (self.where, t))


def parse_expr(text: str, where: str) -> list:
    tokens = _tokenize(text, where)
    if not tokens:
        raise ElabError("%s: empty expression" % where)
    expr = _ExprParser(tokens, where).parse()
    try:
        terms.check_expr_shape(expr, where)
    except KernelError as exc:
        raise ElabError("%s: %s" % (where, exc))
    return expr


# --------------------------------------------------------------------- contract text parser

_HEADER_RE = re.compile(r"^contract\s+([A-Za-z0-9_.-]+)\s*$")
_DESC_RE = re.compile(r'^description\s+("(?:[^"\\]|\\.)*")\s*$')
_GUARD_RE = re.compile(
    r'^guard\s+([A-Za-z_][A-Za-z0-9_]*)\s+("(?:[^"\\]|\\.)*")(?:\s+(waivable))?\s*:\s*(.*)$'
)
_CAP_RE = re.compile(r'^cap\s+([A-Za-z_][A-Za-z0-9_]*)\s+("(?:[^"\\]|\\.)*")\s*:\s*(.*)$')
_BUILTINS_RE = re.compile(r"^builtins\s+(stake|none)\s*$")


def _strip_comment(line: str) -> str:
    in_str = False
    escaped = False
    for i, ch in enumerate(line):
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "#":
                return line[:i]
    return line


def compile_text(text: str, where: str = "<contract>") -> CompiledContract:
    """Compile one `.skc` contract text into a `CompiledContract`."""
    name: str | None = None
    description = ""
    builtins: str | None = None
    guards: list[dict] = []
    ids: set[str] = set()
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw).strip()
        if not line:
            continue
        loc = "%s:%d" % (where, lineno)
        m = _HEADER_RE.match(line)
        if m:
            if name is not None:
                raise ElabError("%s: second contract header" % loc)
            name = m.group(1)
            continue
        m = _DESC_RE.match(line)
        if m:
            description = json.loads(m.group(1))
            continue
        m = _BUILTINS_RE.match(line)
        if m:
            if builtins is not None:
                raise ElabError("%s: second builtins directive" % loc)
            builtins = m.group(1)
            continue
        m = _GUARD_RE.match(line)
        if m:
            gid = m.group(1)
            if gid in ids:
                raise ElabError("%s: duplicate guard id %s" % (loc, gid))
            ids.add(gid)
            reason = json.loads(m.group(2))
            waivable = m.group(3) is not None
            expr = parse_expr(m.group(4), loc)
            guards.append({"id": gid, "kind": "guard", "reason": reason, "waivable": waivable, "expr": expr})
            continue
        m = _CAP_RE.match(line)
        if m:
            gid = m.group(1)
            if gid in ids:
                raise ElabError("%s: duplicate guard id %s" % (loc, gid))
            ids.add(gid)
            reason = json.loads(m.group(2))
            expr = parse_expr(m.group(3), loc)
            guards.append({"id": gid, "kind": "cap", "reason": reason, "waivable": False, "expr": expr})
            continue
        raise ElabError("%s: unknown directive: %s" % (loc, line.split()[0]))
    if name is None:
        raise ElabError("%s: no `contract NAME` header" % where)
    if not guards:
        raise ElabError("%s: contract %s has no guards" % (where, name))
    return CompiledContract(
        name=name,
        description=description,
        guards=tuple(guards),
        source=text,
        builtins=builtins or "stake",
    )


# --------------------------------------------------------------------- specs discovery

def default_specs_dir() -> Path:
    env = os.environ.get("SK_PROOFK_SPECS_DIR")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "specs" / "proofk" / "lanes"
        if candidate.is_dir():
            return candidate
    return Path("specs") / "proofk" / "lanes"


def load_specs(specs_dir: str | os.PathLike | None = None) -> dict[str, CompiledContract]:
    """Compile every `*.skc` in the specs dir; names must be unique."""
    directory = Path(specs_dir) if specs_dir is not None else default_specs_dir()
    if not directory.is_dir():
        raise ElabError("specs directory not found: %s" % directory)
    out: dict[str, CompiledContract] = {}
    for path in sorted(directory.glob("*.skc")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ElabError("cannot read %s: %s" % (path, exc))
        compiled = compile_text(text, where=str(path))
        if compiled.name in out:
            raise ElabError("duplicate contract name %s in %s" % (compiled.name, path))
        out[compiled.name] = compiled
    if not out:
        raise ElabError("no .skc contracts in %s" % directory)
    return out


def find_contract(name: str, specs_dir: str | os.PathLike | None = None) -> CompiledContract:
    specs = load_specs(specs_dir)
    if name not in specs:
        raise ElabError("unknown contract %r (have: %s)" % (name, ", ".join(sorted(specs))))
    return specs[name]


# --------------------------------------------------------------------- requests and proofs

def normalize_request(raw: Mapping[str, Any]) -> dict:
    """A request is a flat map of string to int, bool or str; anything else is refused here."""
    if not isinstance(raw, Mapping):
        raise ElabError("request must be a JSON object")
    out: dict = {}
    for k, v in raw.items():
        if not is_str(k) or not k:
            raise ElabError("request key must be a non-empty string")
        if not is_scalar(v):
            raise ElabError("request value of %r must be int, bool or str (micro-dollars for money)" % k)
        out[k] = v
    return out


def _eval_node(expr: list, request: dict) -> tuple[Any, dict]:
    op = expr[0]
    if op == "lit":
        v = expr[1]
        return v, {"op": "lit", "v": v}
    if op == "var":
        name = expr[1]
        if name not in request:
            raise ElabError("variable is not bound: %s" % name)
        v = request[name]
        return v, {"op": "var", "v": v}
    if op == "not":
        a, na = _eval_node(expr[1], request)
        try:
            v = terms.apply_op("not", a)
        except KernelError as exc:
            raise ElabError(str(exc))
        return v, {"op": "not", "a": na, "v": v}
    a, na = _eval_node(expr[1], request)
    b, nb = _eval_node(expr[2], request)
    try:
        v = terms.apply_op(op, a, b)
    except KernelError as exc:
        raise ElabError(str(exc))
    return v, {"op": op, "a": na, "b": nb, "v": v}


def _builtin_problem(request: dict, builtins: str = "stake") -> str | None:
    return kernel._builtin_problem(request, builtins)


def elaborate(contract: CompiledContract, request: Mapping[str, Any], claim: str = "auto") -> dict:
    """Build a certificate document for `request` under `contract`.

    `claim` is `"auto"` (prove whichever verdict the contract gives) or an explicit
    `"allow"` / `"refuse"` (which builds a candidate proof for that claim even when it is
    false, so the kernel can reject a decision that does not satisfy the contract).
    """
    if claim not in ("auto", "allow", "refuse"):
        raise ElabError("claim must be auto, allow or refuse")
    req = normalize_request(request)
    rows: list[tuple[dict, bool, dict]] = []
    for g in contract.guards:
        value, node = _eval_node(g["expr"], req)
        if not is_bool(value):
            raise ElabError("guard %s is not a boolean condition" % g["id"])
        rows.append((g, value, node))

    def waived_ok(g: dict) -> bool:
        return bool(g["waivable"]) and req.get(kernel.WAIVER_PREFIX + g["id"]) is True

    builtin = _builtin_problem(req, contract.builtins)
    allowed = builtin is None and all(value is True or waived_ok(g) for g, value, _n in rows)

    if claim == "auto":
        kind = "allow" if allowed else "refuse"
    else:
        kind = claim

    if kind == "allow":
        entries = [
            {
                "id": g["id"],
                "node": node,
                "waived": (value is not True) and waived_ok(g),
            }
            for g, value, node in rows
        ]
        proof: dict = {"claim": {"kind": "allow"}, "guards": entries}
    else:
        proof = {}
        for g, value, node in rows:
            if value is False and not waived_ok(g):
                proof = {"claim": {"kind": "refuse", "blocker": {"id": g["id"]}}, "node": node}
                break
        if not proof:
            if builtin is not None:
                proof = {"claim": {"kind": "refuse", "blocker": {"builtin": builtin}}}
            else:
                raise ElabError("no blocker: the request satisfies the contract, so refuse cannot be proved")

    doc: dict = {
        "certificate": 1,
        "kernel": kernel.KERNEL_VERSION,
        "contract": contract.name,
        "contract_source": contract.source,
        "contract_digest": contract.digest(),
        "request": req,
        "request_digest": digest_obj(req),
        "proof": proof,
    }
    doc["certificate_digest"] = digest_obj(doc)
    return doc


def _contract_from_certificate(doc: dict, specs_dir: str | os.PathLike | None) -> CompiledContract:
    source = doc.get("contract_source")
    if is_str(source):
        return compile_text(source, where="certificate.contract_source")
    name = doc.get("contract")
    if is_str(name):
        return find_contract(name, specs_dir)
    raise ElabError("certificate carries neither contract_source nor a contract name")


def verify_certificate(
    doc: Any,
    specs_dir: str | os.PathLike | None = None,
    kernel_mode: str = "fast",
) -> dict:
    """Recheck a finished certificate; never trusts the elaborator's verdict.

    `kernel_mode` is `"fast"` (`kernel.judge`), `"reference"` (`reference.judge_ref`) or
    `"both"` (both must accept and agree). Returns `{"accepted": bool, ...}`.
    """
    if kernel_mode not in ("fast", "reference", "both"):
        raise ElabError("kernel must be fast, reference or both")
    if not isinstance(doc, dict):
        return {"accepted": False, "kernel": kernel_mode, "error": "certificate is not an object", "verdict": None}
    if doc.get("certificate") != 1:
        return {"accepted": False, "kernel": kernel_mode, "error": "unsupported certificate version", "verdict": None}
    if doc.get("kernel") != kernel.KERNEL_VERSION:
        return {"accepted": False, "kernel": kernel_mode, "error": "kernel version mismatch", "verdict": None}

    claimed_digest = doc.get("certificate_digest")
    body = {k: v for k, v in doc.items() if k != "certificate_digest"}
    if claimed_digest is not None and claimed_digest != digest_obj(body):
        return {"accepted": False, "kernel": kernel_mode, "error": "certificate digest mismatch", "verdict": None}

    try:
        contract = _contract_from_certificate(doc, specs_dir)
    except ElabError as exc:
        return {"accepted": False, "kernel": kernel_mode, "error": str(exc), "verdict": None}
    if contract.name != doc.get("contract") or contract.digest() != doc.get("contract_digest"):
        return {
            "accepted": False,
            "kernel": kernel_mode,
            "error": "certificate contract does not match its source / digest",
            "verdict": None,
        }
    request = doc.get("request")
    try:
        if digest_obj(request) != doc.get("request_digest"):
            return {"accepted": False, "kernel": kernel_mode, "error": "request digest mismatch", "verdict": None}
    except WireError as exc:
        return {"accepted": False, "kernel": kernel_mode, "error": str(exc), "verdict": None}
    proof = doc.get("proof")

    verdicts: dict[str, dict] = {}
    if kernel_mode in ("fast", "both"):
        try:
            verdicts["fast"] = kernel.judge(contract.wire(), request, proof)
        except KernelError as exc:
            return {
                "accepted": False,
                "kernel": kernel_mode,
                "error": "kernel: %s" % exc,
                "verdict": None,
                "certificate_digest": claimed_digest,
            }
    if kernel_mode in ("reference", "both"):
        try:
            verdicts["reference"] = judge_ref(contract.wire(), request, proof)
        except RefRejection as exc:
            return {
                "accepted": False,
                "kernel": kernel_mode,
                "error": "reference: %s" % exc,
                "verdict": None,
                "certificate_digest": claimed_digest,
            }
    if kernel_mode == "both" and verdicts.get("fast") != verdicts.get("reference"):
        return {
            "accepted": False,
            "kernel": kernel_mode,
            "error": "the two kernels disagree",
            "verdict": None,
            "verdicts": verdicts,
            "certificate_digest": claimed_digest,
        }
    verdict = verdicts["fast" if kernel_mode in ("fast", "both") else "reference"]
    return {
        "accepted": True,
        "kernel": kernel_mode,
        "verdict": verdict,
        "certificate_digest": claimed_digest,
    }
