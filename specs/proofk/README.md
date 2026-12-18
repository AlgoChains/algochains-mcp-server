# specs/proofk - AlgoChains MCP server contracts

- `lanes/account-protection.skc` states the default pre-trade account protection guards of
  `src/algochains_mcp/account_protection/guards.py` (positive equity, daily loss soft 2% /
  hard 5%, drawdown block 10% / flatten 15%, order notional 25% of equity, futures contracts
  per equity). Percentages are integer basis points; money is integer micro-dollars.
- `lanes/real-data-only.skc` states the pyproject / AGENTS "real data only" rule: no
  synthetic, placeholder or invented values returned as real data.

Both use `builtins none` (not order-size contracts). Run
`python -m algochains_mcp.proofk check-specs` after editing. The kernel is in
`src/algochains_mcp/proofk/`; same architecture and contract language as
`sportkings.proofk` (`docs/proofk/README.md` here is the short local guide).
