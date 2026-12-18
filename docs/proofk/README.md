# proofk - AlgoChains MCP server

The MCP server carries the same Rattle/AnTT-style proof kernel as the rest of the stack
(`src/algochains_mcp/proofk/`), standard-library only and read-only.

| contract | file | grounded in |
|---|---|---|
| `account-protection` | `specs/proofk/lanes/account-protection.skc` | `account_protection/guards.py` defaults: equity > 0, daily loss soft 2% / hard 5%, drawdown block 10% / flatten 15%, order notional max 25% of equity, futures contracts per equity |
| `real-data-only` | `specs/proofk/lanes/real-data-only.skc` | pyproject / root AGENTS: real data only - no synthetic, placeholder or invented values |

Percentages are integer basis points; money is integer micro-dollars; both contracts use
`builtins none`.

```sh
python -m algochains_mcp.proofk check-specs
python -m algochains_mcp.proofk info account-protection
python -m algochains_mcp.proofk check account-protection --request req.json --kernel both --out cert.json
python -m algochains_mcp.proofk verify cert.json --kernel both
```

Trusted base: `kernel.py` + `terms.py` (pure, no I/O, no globals), digest checks in
`elab.verify_certificate`, CPython exact integers and stdlib. `elab.py` is trusted for what
the contract text means and what the request holds. Cache hits are rechecked. proofk checks
only: it never calls a broker, a tool handler, Tradovate or the network.
