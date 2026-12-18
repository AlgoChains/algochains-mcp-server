"""proofk - a Rattle/AnTT-style proof kernel for AlgoChains MCP server contracts.

Same kernel architecture as `sportkings.proofk` and `algochains_tower.proofk`. Contracts
(account-protection guards, real-data-only) live in `specs/proofk/lanes/`; CLI:
`python -m algochains_mcp.proofk list|info|check|verify|check-specs`. Checks only: never
calls a broker, tool handler or network.
"""

from __future__ import annotations

__all__ = ["kernel", "terms", "elab", "reference", "wire", "cache"]

VERSION = "1.0.0"
