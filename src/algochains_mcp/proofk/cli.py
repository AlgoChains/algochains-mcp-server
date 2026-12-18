"""Command line for the proof kernel.

    python -m sportkings.proofk list [--specs DIR] [--json]
    python -m sportkings.proofk info NAME [--specs DIR] [--json]
    python -m sportkings.proofk check NAME (--request FILE|-) [--claim auto|allow|refuse]
                                   [--no-cache] [--cache-dir DIR] [--kernel fast|reference|both]
                                   [--out FILE] [--json]
    python -m sportkings.proofk verify FILE [--specs DIR] [--kernel fast|reference|both] [--json]
    python -m sportkings.proofk check-specs [--specs DIR] [--json]

Exit status (after AnTT's): 0 accepted / valid verdict, 1 a rejected proof, 2 a wrong call or
a contract / request that does not elaborate.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import kernel
from .cache import cache_key, default_cache_dir, load, store
from .elab import (
    ElabError,
    default_specs_dir,
    elaborate,
    find_contract,
    load_specs,
    verify_certificate,
)
from .wire import WireError, canonical_json, load_json


def _fmt_micros(v: int) -> str:
    sign = "-" if v < 0 else ""
    a = abs(v)
    return "%s$%d.%06d" % (sign, a // 1_000_000, a % 1_000_000)


def _verdict_line(verdict: dict) -> str:
    if verdict.get("verdict") == "allow":
        return "ALLOW stake=%s" % _fmt_micros(verdict.get("stake_micros", 0))
    blocker = verdict.get("blocker", {})
    name = blocker.get("id") or blocker.get("builtin") or "?"
    reason = verdict.get("reason", "")
    return "REFUSE blocker=%s%s" % (name, (" reason=%s" % reason) if reason else "")


def _read_request(path: str) -> dict:
    if path == "-":
        text = sys.stdin.read()
    else:
        text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ElabError("request is not valid JSON: %s" % exc)
    if not isinstance(data, dict):
        raise ElabError("request must be a JSON object")
    return data


def _emit(args, payload: dict, text: str, code: int = 0) -> int:
    if getattr(args, "json", False):
        print(canonical_json(payload).decode("ascii"))
    else:
        print(text)
    return code


def cmd_list(args) -> int:
    specs = load_specs(args.specs)
    rows = [
        {"name": c.name, "digest": c.digest(), "guards": len(c.guards), "description": c.description}
        for _, c in sorted(specs.items())
    ]
    text = "\n".join("%s\t%s\t%d guards\t%s" % (r["name"], r["digest"][:12], r["guards"], r["description"]) for r in rows)
    return _emit(args, {"contracts": rows}, text)


def cmd_info(args) -> int:
    c = find_contract(args.name, args.specs)
    guards = []
    for g in c.guards:
        guards.append(
            {
                "id": g["id"],
                "kind": g["kind"],
                "waivable": g["waivable"],
                "reason": g["reason"],
                "expr": g["expr"],
            }
        )
    payload = {
        "name": c.name,
        "description": c.description,
        "digest": c.digest(),
        "kernel": kernel.KERNEL_VERSION,
        "guards": guards,
    }
    lines = ["contract %s" % c.name, "digest   %s" % payload["digest"], "kernel   %s" % kernel.KERNEL_VERSION]
    if c.description:
        lines.append("desc     %s" % c.description)
    for g in guards:
        lines.append(
            "  %-10s %-5s %-9s %-22s %s"
            % (g["kind"], g["id"], "waivable" if g["waivable"] else "", g["reason"], json.dumps(g["expr"]))
        )
    return _emit(args, payload, "\n".join(lines))


def cmd_check_specs(args) -> int:
    specs = load_specs(args.specs)
    rows = [{"name": c.name, "digest": c.digest(), "guards": len(c.guards)} for _, c in sorted(specs.items())]
    text = "compiled %d contracts from %s\n" % (len(rows), args.specs or default_specs_dir()) + "\n".join(
        "%s\t%s\t%d guards" % (r["name"], r["digest"], r["guards"]) for r in rows
    )
    return _emit(args, {"contracts": rows, "kernel": kernel.KERNEL_VERSION}, text)


def _verify_with_mode(doc, specs, mode: str) -> dict:
    return verify_certificate(doc, specs_dir=specs, kernel_mode=mode)


def cmd_check(args) -> int:
    contract = find_contract(args.name, args.specs)
    raw = _read_request(args.request)
    doc = elaborate(contract, raw, args.claim)
    cache_hit = False
    cache_dir = Path(args.cache_dir) if args.cache_dir else default_cache_dir()
    key = cache_key(contract.digest(), doc["request_digest"], args.claim)
    report = None
    if not args.no_cache:
        cached = load(cache_dir, key, recheck=lambda cert: _verify_with_mode(cert, args.specs, "fast"))
        if cached is not None and cached.get("certificate_digest") == doc.get("certificate_digest"):
            doc = cached
            cache_hit = True
    report = _verify_with_mode(doc, args.specs, args.kernel)
    if args.out and report.get("accepted"):
        Path(args.out).write_bytes(canonical_json(doc) + b"\n")
    if report.get("accepted") and not args.no_cache and not cache_hit:
        store(cache_dir, key, doc)
    payload = {
        "contract": contract.name,
        "contract_digest": contract.digest(),
        "certificate_digest": doc.get("certificate_digest"),
        "accepted": report.get("accepted"),
        "verdict": report.get("verdict"),
        "kernel": args.kernel,
        "cache_hit": cache_hit,
        "error": report.get("error"),
    }
    if report.get("accepted"):
        text = "%s  contract=%s digest=%s%s" % (
            _verdict_line(report["verdict"]),
            contract.name,
            doc["certificate_digest"][:12],
            "  (cache)" if cache_hit else "",
        )
        return _emit(args, payload, text)
    return _emit(args, payload, "REJECTED: %s" % report.get("error"), code=1)


def cmd_verify(args) -> int:
    doc = load_json(args.file)
    report = verify_certificate(doc, specs_dir=args.specs, kernel_mode=args.kernel)
    payload = {
        "accepted": report.get("accepted"),
        "verdict": report.get("verdict"),
        "kernel": args.kernel,
        "certificate_digest": report.get("certificate_digest"),
        "error": report.get("error"),
    }
    if report.get("accepted"):
        return _emit(args, payload, "%s  kernel=%s  digest=%s" % (
            _verdict_line(report["verdict"]), args.kernel, (report.get("certificate_digest") or "")[:12]
        ))
    return _emit(args, payload, "REJECTED: %s" % report.get("error"), code=1)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m %s" % (__package__ or "proofk"), description="AlgoChains proof kernel CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_specs(sp):
        sp.add_argument("--specs", default=None, help="directory of .skc contracts (default: specs/proofk/lanes)")
        sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("list", help="list contracts")
    add_specs(sp)
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("info", help="show one contract and its digest")
    sp.add_argument("name")
    add_specs(sp)
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("check", help="elaborate a request and recheck its proof")
    sp.add_argument("name")
    sp.add_argument("--request", required=True, help="request JSON file, or - for stdin")
    sp.add_argument("--claim", choices=("auto", "allow", "refuse"), default="auto")
    sp.add_argument("--no-cache", action="store_true")
    sp.add_argument("--cache-dir", default=None)
    sp.add_argument("--kernel", choices=("fast", "reference", "both"), default="fast")
    sp.add_argument("--out", default=None, help="write the certificate JSON here when accepted")
    add_specs(sp)
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("verify", help="recheck a finished certificate (no elaboration of the verdict)")
    sp.add_argument("file")
    sp.add_argument("--kernel", choices=("fast", "reference", "both"), default="fast")
    add_specs(sp)
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("check-specs", help="compile every contract in the specs dir")
    add_specs(sp)
    sp.set_defaults(func=cmd_check_specs)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ElabError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    except WireError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
