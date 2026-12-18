"""proofk CLI and cache tests for the AlgoChains MCP server contracts."""

from __future__ import annotations

import json
import pathlib

from algochains_mcp.proofk import cli, kernel

SPECS_DIR = str(pathlib.Path(__file__).resolve().parents[1] / "specs" / "proofk" / "lanes")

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


def _run(capsys, argv):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_check_specs_list_info(capsys):
    code, out, _ = _run(capsys, ["check-specs", "--specs", SPECS_DIR, "--json"])
    assert code == 0
    names = {r["name"] for r in json.loads(out)["contracts"]}
    assert names == {"account-protection", "real-data-only"}
    code, out, _ = _run(capsys, ["info", "account-protection", "--specs", SPECS_DIR, "--json"])
    assert code == 0
    info = json.loads(out)
    assert info["kernel"] == kernel.KERNEL_VERSION
    assert {g["id"] for g in info["guards"]} >= {"equity_positive", "daily_loss_soft", "order_size"}
    code, _out, err = _run(capsys, ["info", "nope", "--specs", SPECS_DIR])
    assert code == 2 and "unknown contract" in err


def test_check_verify_and_cache(tmp_path, capsys):
    req_file = tmp_path / "req.json"
    req_file.write_text(json.dumps(PROTECT_REQ), encoding="utf-8")
    cert_file = tmp_path / "cert.json"
    cache_dir = tmp_path / "cache"
    base = ["check", "account-protection", "--request", str(req_file), "--specs", SPECS_DIR,
            "--cache-dir", str(cache_dir), "--json"]

    code, out, _ = _run(capsys, base + ["--kernel", "both", "--out", str(cert_file)])
    assert code == 0
    payload = json.loads(out)
    assert payload["accepted"] and payload["verdict"] == {"verdict": "allow"}
    assert payload["cache_hit"] is False and cert_file.is_file()

    code, out, _ = _run(capsys, base)
    assert code == 0 and json.loads(out)["cache_hit"] is True

    code, out, _ = _run(capsys, ["verify", str(cert_file), "--kernel", "both", "--json"])
    assert code == 0 and json.loads(out)["accepted"]

    doc = json.loads(cert_file.read_text(encoding="utf-8"))
    doc["request"]["daily_loss_bp"] = 900
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(doc), encoding="utf-8")
    code, out, _ = _run(capsys, ["verify", str(bad), "--json"])
    assert code == 1 and not json.loads(out)["accepted"]

    # explicit allow for a blocked request is rejected (exit 1)
    req_file.write_text(json.dumps(dict(PROTECT_REQ, daily_loss_bp=900)), encoding="utf-8")
    code, out, _ = _run(capsys, ["check", "account-protection", "--request", str(req_file), "--claim", "allow",
                                 "--specs", SPECS_DIR, "--no-cache", "--json"])
    assert code == 1 and not json.loads(out)["accepted"]


def test_bad_request_exits_two(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(dict(PROTECT_REQ, equity_micros=1.5)), encoding="utf-8")
    code, _out, err = _run(capsys, ["check", "account-protection", "--request", str(bad), "--specs", SPECS_DIR, "--no-cache"])
    assert code == 2 and "int, bool or str" in err
