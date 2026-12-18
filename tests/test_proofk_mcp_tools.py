"""Read-only proofk MCP tools: handlers, tiers, certificate round trip, fail-closed errors."""

from __future__ import annotations

import asyncio

from algochains_mcp.handlers.proofk import PROOFK_HANDLERS
from algochains_mcp.proofk import kernel
from algochains_mcp.tool_danger_tiers import TIER_READ_ONLY, get_danger_tier


def _run(coro):
    return asyncio.run(coro)


PROTECT_REQ = {
    "equity_micros": 100_000_000,
    "daily_loss_bp": 50,
    "daily_soft_limit_bp": 200,
    "daily_hard_limit_bp": 500,
    "drawdown_bp": 100,
    "drawdown_block_bp": 1000,
    "drawdown_flatten_bp": 1500,
    "order_notional_pct_bp": 1000,
    "max_order_pct_bp": 2500,
    "notional_micros": 10_000_000,
    "futures": False,
    "qty": 1,
    "futures_max_contracts": 20,
}


def test_handler_names_and_are_tier_zero():
    names = {"proofk_list_contracts", "proofk_check_request", "proofk_verify_certificate"}
    assert set(PROOFK_HANDLERS) == names
    for name in names:
        assert get_danger_tier(name) == TIER_READ_ONLY


def test_list_contracts_returns_names_digests_and_kernel():
    out = _run(PROOFK_HANDLERS["proofk_list_contracts"]({}))
    assert out["status"] == "ok" and out["kernel"] == kernel.KERNEL_VERSION
    assert out["count"] == 2 == len(out["contracts"])
    names = {c["name"] for c in out["contracts"]}
    assert names == {"account-protection", "real-data-only"}
    assert all(len(c["digest"]) == 64 and c["builtins"] == "none" for c in out["contracts"])


def test_check_request_allow_refuse_and_certificate_round_trip():
    check = PROOFK_HANDLERS["proofk_check_request"]
    out = _run(check({"contract": "account-protection", "request": PROTECT_REQ, "kernel_mode": "both",
                      "include_certificate": True}))
    assert out["status"] == "ok" and out["accepted"] and out["contract"] == "account-protection"
    assert out["verdict"] == {"verdict": "allow"}
    cert = out["certificate"]
    assert isinstance(cert, dict)

    verify = PROOFK_HANDLERS["proofk_verify_certificate"]
    v = _run(verify({"certificate": cert, "kernel_mode": "both"}))
    assert v["status"] == "ok" and v["accepted"] and v["verdict"] == {"verdict": "allow"}

    # request above the daily-loss budget refuses with a real blocker
    blocked = dict(PROTECT_REQ, daily_loss_bp=900)
    r = _run(check({"contract": "account-protection", "request": blocked}))
    assert r["status"] == "ok" and r["accepted"] and r["verdict"]["verdict"] == "refuse"

    # explicit false allow claim is rejected (accepted False), still status ok
    bad_claim = _run(check({"contract": "account-protection", "request": blocked, "claim": "allow"}))
    assert bad_claim["status"] == "ok" and bad_claim["accepted"] is False

    # real-data-only contract works too
    rd = _run(check({"contract": "real-data-only",
                     "request": {"synthetic_data": False, "placeholder_data": False, "invented_entity": False}}))
    assert rd["accepted"] and rd["verdict"] == {"verdict": "allow"}
    rd_bad = _run(check({"contract": "real-data-only",
                         "request": {"synthetic_data": True, "placeholder_data": False, "invented_entity": False}}))
    assert rd_bad["accepted"] and rd_bad["verdict"]["verdict"] == "refuse"


def test_tampered_certificate_is_rejected_by_verify_tool():
    check = PROOFK_HANDLERS["proofk_check_request"]
    out = _run(check({"contract": "account-protection", "request": PROTECT_REQ, "include_certificate": True}))
    cert = out["certificate"]
    bad = dict(cert)
    proof = dict(cert["proof"])
    guards = [dict(g) for g in proof["guards"]]
    guards[0] = dict(guards[0], node=dict(guards[0]["node"], v=False))
    proof["guards"] = guards
    bad["proof"] = proof
    v = _run(PROOFK_HANDLERS["proofk_verify_certificate"]({"certificate": bad}))
    assert v["status"] == "ok" and v["accepted"] is False


def test_proofk_tools_are_wired_into_server_source():
    """Static wiring gate: the server cannot be imported under mcp 2.x in this env, so check the
    import, registry merge, tool definitions, Tier-1 list, danger tiers and manifest entries."""
    import pathlib

    src_root = pathlib.Path(__file__).resolve().parents[1] / "src" / "algochains_mcp"
    server = (src_root / "server.py").read_text(encoding="utf-8")
    assert "from .handlers.proofk import PROOFK_HANDLERS" in server
    assert "**PROOFK_HANDLERS" in server
    for name in PROOFK_HANDLERS:
        assert ('Tool(name="%s"' % name) in server, name
        assert ('"%s"' % name) in server
    # Tier-1 block and annotations block both mention every tool
    tier1 = server[server.index("TIER1_TOOL_NAMES = {"):server.index("TIER1_TOOL_NAMES = {") + 12000]
    for name in PROOFK_HANDLERS:
        assert ('"%s"' % name) in tier1, name
    tiers = (src_root / "tool_danger_tiers.py").read_text(encoding="utf-8")
    manifest = (src_root / "tool_manifest.py").read_text(encoding="utf-8")
    for name in PROOFK_HANDLERS:
        assert ('"%s": TIER_READ_ONLY' % name) in tiers, name
        assert ('"%s": {"implementation_status": "full"' % name) in manifest, name


def test_invalid_arguments_fail_closed_with_typed_error():
    check = PROOFK_HANDLERS["proofk_check_request"]
    for args in (
        {},
        {"contract": "account-protection"},
        {"contract": "account-protection", "request": [1, 2]},
        {"contract": "account-protection", "request": PROTECT_REQ, "claim": "maybe"},
        {"contract": "account-protection", "request": PROTECT_REQ, "kernel_mode": "slow"},
        {"contract": "no-such", "request": PROTECT_REQ},
    ):
        out = _run(check(args))
        assert out["status"] == "error" and out["error_type"] in (
            "InvalidArgument", "UnknownContract", "ElabError"
        ), args
    bad = _run(PROOFK_HANDLERS["proofk_verify_certificate"]({"certificate": "nope"}))
    assert bad["status"] == "error" and bad["error_type"] == "InvalidArgument"
