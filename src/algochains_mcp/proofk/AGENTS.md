# proofk (`src/algochains_mcp/proofk/*.py`)

Purpose: a Rattle/AnTT-style proof kernel for AlgoChains MCP server contracts. Same kernel
modules as `sportkings.proofk` and `algochains_tower.proofk`. Contracts:
`specs/proofk/lanes/` (`account-protection`, `real-data-only`).

Entry points: `python -m algochains_mcp.proofk check-specs|list|info|check|verify`;
`elab.elaborate` / `elab.verify_certificate`; `kernel.judge`; `reference.judge_ref`.

Rules:
- `kernel.py` is the trusted base: pure, no I/O, no environment, no globals; fail closed;
  exact integers only; step limit. Never relax it to make a request pass.
- `reference.py` stays independent.
- `elab.py` is untrusted for verdicts; `verify_certificate` recomputes every digest.
- The cache is an optimisation only; every hit is rechecked.
- Proofk checks only: it does not call a broker, a tool handler, Tradovate, RPC or the
  network, and must not be wired into execution without a reviewed change.
- Contract thresholds come from `account_protection/guards.py` defaults; change a spec only
  with that citation and update `tests/test_proofk_kernel.py`.

Tests: `pytest tests/test_proofk_kernel.py tests/test_proofk_cli.py -q`.
