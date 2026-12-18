"""proofk kernel tests for the AlgoChains MCP server contracts."""

from __future__ import annotations

import copy
import pathlib

import pytest

from algochains_mcp.proofk import kernel, reference
from algochains_mcp.proofk.elab import compile_text, elaborate, load_specs, verify_certificate
from algochains_mcp.proofk.terms import KernelError
from algochains_mcp.proofk.wire import digest_obj

SPECS_DIR = str(pathlib.Path(__file__).resolve().parents[1] / "specs" / "proofk" / "lanes")


def _verdict(name, request):
    c = load_specs(SPECS_DIR)[name]
    doc = elaborate(c, request, "auto")
    rep = verify_certificate(doc, kernel_mode="both")
    assert rep["accepted"], rep.get("error")
    return rep["verdict"]


def test_specs_compile_and_have_stable_digests():
    specs = load_specs(SPECS_DIR)
    assert set(specs) == {"account-protection", "real-data-only"}
    for name, c in specs.items():
        assert len(c.digest()) == 64, name
        assert c.builtins == "none", name
        assert compile_text(c.source).digest() == c.digest()


PROTECT_OK = {
    "equity_micros": 100_000_000,     # $100 equity
    "daily_loss_bp": 50,             # 0.5% of equity lost today
    "daily_soft_limit_bp": 200,      # default 2%
    "daily_hard_limit_bp": 500,      # default 5%
    "drawdown_bp": 100,              # 1% from peak
    "drawdown_block_bp": 1000,       # default 10%
    "drawdown_flatten_bp": 1500,     # default 15%
    "order_notional_pct_bp": 1000,   # 10% of equity
    "max_order_pct_bp": 2500,        # default 25%
    "notional_micros": 10_000_000,
    "futures": False,
    "qty": 1,
    "futures_max_contracts": 20,
}


def test_account_protection_contract_guards():
    assert _verdict("account-protection", PROTECT_OK) == {"verdict": "allow"}
    for over, blocker in (
        ({"equity_micros": 0}, "equity_positive"),
        ({"equity_micros": -1}, "equity_positive"),
        ({"daily_loss_bp": 200}, "daily_loss_soft"),
        ({"daily_loss_bp": 500}, "daily_loss_soft"),
        ({"drawdown_bp": 1000}, "drawdown_block"),
        ({"drawdown_bp": 1500}, "drawdown_block"),
        ({"order_notional_pct_bp": 2501}, "order_size"),
        ({"notional_micros": -1}, "positive_stake_hint"),
        ({"futures": True, "qty": 21}, "futures_contracts"),
    ):
        v = _verdict("account-protection", dict(PROTECT_OK, **over))
        assert v["verdict"] == "refuse" and v["blocker"] == {"id": blocker}, over
    # a futures order within the limit passes
    assert _verdict("account-protection", dict(PROTECT_OK, futures=True, qty=20)) == {"verdict": "allow"}


REAL_OK = {"synthetic_data": False, "placeholder_data": False, "invented_entity": False}


def test_real_data_only_contract():
    assert _verdict("real-data-only", REAL_OK) == {"verdict": "allow"}
    for field, blocker in (
        ("synthetic_data", "no_synthetic"),
        ("placeholder_data", "no_placeholder"),
        ("invented_entity", "no_invented"),
    ):
        v = _verdict("real-data-only", dict(REAL_OK, **{field: True}))
        assert v["verdict"] == "refuse" and v["blocker"] == {"id": blocker}, field


def test_tampered_body_is_rejected_by_both_checkers_when_resealed():
    c = load_specs(SPECS_DIR)["account-protection"]
    doc = elaborate(c, PROTECT_OK, "auto")
    bad = copy.deepcopy(doc)
    bad["proof"]["guards"][0]["node"]["v"] = False
    bad["certificate_digest"] = digest_obj({k: v for k, v in bad.items() if k != "certificate_digest"})
    with pytest.raises(KernelError):
        kernel.judge(c.wire(), PROTECT_OK, bad["proof"])
    with pytest.raises(reference.RefRejection):
        reference.judge_ref(c.wire(), PROTECT_OK, bad["proof"])
    assert not verify_certificate(bad, SPECS_DIR, "both")["accepted"]
    # an envelope edit without resealing is caught by the digest check
    good = copy.deepcopy(doc)
    good["certificate_digest"] = "0" * 64
    assert not verify_certificate(good, SPECS_DIR, "fast")["accepted"]


def test_forged_cap_waivable_and_unknown_builtins_rejected():
    c = load_specs(SPECS_DIR)["real-data-only"]
    doc = elaborate(c, REAL_OK, "auto")
    wire2 = c.wire()
    wire2["guards"][0]["kind"] = "cap"
    wire2["guards"][0]["waivable"] = True
    with pytest.raises(KernelError):
        kernel.judge(wire2, REAL_OK, doc["proof"])
    with pytest.raises(reference.RefRejection):
        reference.judge_ref(wire2, REAL_OK, doc["proof"])
    wire3 = c.wire()
    wire3["builtins"] = "weird"
    with pytest.raises(KernelError):
        kernel.judge(wire3, REAL_OK, doc["proof"])
    with pytest.raises(reference.RefRejection):
        reference.judge_ref(wire3, REAL_OK, doc["proof"])


def test_explicit_false_claim_is_rejected():
    c = load_specs(SPECS_DIR)["real-data-only"]
    req = dict(REAL_OK, synthetic_data=True)
    doc = elaborate(c, req, "allow")
    assert not verify_certificate(doc, SPECS_DIR, "fast")["accepted"]
