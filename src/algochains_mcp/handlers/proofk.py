"""Read-only proofk verification tools for the AlgoChains MCP server.

These handlers are pure Tier-0 checks: list the bundled `.skc` contracts, elaborate and
kernel-check a request against a contract, or recheck a finished certificate. They never
call a broker, a tool handler, the network or an executor, and never write files.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from ..proofk import kernel
from ..proofk.elab import ElabError, elaborate, load_specs, verify_certificate
from ..proofk.wire import WireError

Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
_KERNEL_MODES = ("fast", "reference", "both")


def _specs() -> tuple[dict | None, dict | None]:
    try:
        return load_specs(), None
    except ElabError as exc:
        return None, {"status": "error", "error_type": "ElabError", "error": str(exc)}


def _kernel_mode(arguments: dict[str, Any]) -> tuple[str | None, dict | None]:
    mode = arguments.get("kernel_mode", "fast")
    if mode not in _KERNEL_MODES:
        return None, {
            "status": "error",
            "error_type": "InvalidArgument",
            "error": "kernel_mode must be one of fast, reference, both",
        }
    return mode, None


async def proofk_list_contracts(arguments: dict[str, Any]) -> dict[str, Any]:
    specs, err = _specs()
    if err is not None:
        return err
    contracts = [
        {
            "name": c.name,
            "builtins": c.builtins,
            "guards": len(c.guards),
            "digest": c.digest(),
            "description": c.description,
        }
        for _, c in sorted(specs.items())
    ]
    return {
        "status": "ok",
        "kernel": kernel.KERNEL_VERSION,
        "contracts": contracts,
        "count": len(contracts),
    }


async def proofk_check_request(arguments: dict[str, Any]) -> dict[str, Any]:
    name = str(arguments.get("contract") or "").strip()
    if not name:
        return {"status": "error", "error_type": "InvalidArgument", "error": "contract is required"}
    request = arguments.get("request")
    if not isinstance(request, dict):
        return {"status": "error", "error_type": "InvalidArgument", "error": "request must be a JSON object"}
    claim = arguments.get("claim", "auto")
    if claim not in ("auto", "allow", "refuse"):
        return {"status": "error", "error_type": "InvalidArgument", "error": "claim must be auto, allow or refuse"}
    mode, mode_err = _kernel_mode(arguments)
    if mode_err is not None:
        return mode_err
    specs, err = _specs()
    if err is not None:
        return err
    if name not in specs:
        return {
            "status": "error",
            "error_type": "UnknownContract",
            "error": "unknown contract %r" % name,
            "available": sorted(specs),
        }
    try:
        doc = elaborate(specs[name], request, claim)
    except (ElabError, WireError) as exc:
        return {"status": "error", "error_type": "ElabError", "error": str(exc)}
    report = verify_certificate(doc, kernel_mode=mode)
    out: dict[str, Any] = {
        "status": "ok",
        "contract": name,
        "contract_digest": doc.get("contract_digest"),
        "request_digest": doc.get("request_digest"),
        "certificate_digest": doc.get("certificate_digest"),
        "kernel": mode,
        "accepted": bool(report.get("accepted")),
        "verdict": report.get("verdict"),
        "error": report.get("error"),
    }
    if arguments.get("include_certificate") is True:
        out["certificate"] = doc
    return out


async def proofk_verify_certificate(arguments: dict[str, Any]) -> dict[str, Any]:
    certificate = arguments.get("certificate")
    if not isinstance(certificate, dict):
        return {"status": "error", "error_type": "InvalidArgument", "error": "certificate must be a JSON object"}
    mode, mode_err = _kernel_mode(arguments)
    if mode_err is not None:
        return mode_err
    report = verify_certificate(certificate, kernel_mode=mode)
    return {
        "status": "ok",
        "kernel": mode,
        "accepted": bool(report.get("accepted")),
        "verdict": report.get("verdict"),
        "certificate_digest": report.get("certificate_digest"),
        "error": report.get("error"),
    }


PROOFK_HANDLERS: dict[str, Handler] = {
    "proofk_list_contracts": proofk_list_contracts,
    "proofk_check_request": proofk_check_request,
    "proofk_verify_certificate": proofk_verify_certificate,
}
