"""Canonical bytes and content digests for proofk documents.

One canonical JSON writer for everything (contracts, requests, certificates), so a digest means
the same thing to every process and host: keys sorted, no whitespace, ASCII only, integers only
(floats are refused, never rounded). SHA-256 hex digests address contracts, requests, proofs
and cache entries.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


class WireError(Exception):
    """The value is not representable in the canonical wire format."""


def _check(obj: Any) -> Any:
    if obj is None or type(obj) in (bool, int, str):
        return obj
    if type(obj) is float:
        raise WireError("floats are not representable; use exact integers (micro-dollars)")
    if isinstance(obj, (list, tuple)):
        return [_check(x) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str):
                raise WireError("wire object keys must be strings")
            out[k] = _check(v)
        return out
    raise WireError("unsupported wire type: %s" % type(obj).__name__)


def canonical_json(obj: Any) -> bytes:
    """Canonical UTF-8 bytes of a wire value (sorted keys, compact, ASCII)."""
    clean = _check(obj)
    return json.dumps(
        clean, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_obj(obj: Any) -> str:
    """SHA-256 hex of the canonical bytes of `obj`."""
    return digest_bytes(canonical_json(obj))


def load_json(path: str | "Path") -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def dump_json(obj: Any, path: str | "Path") -> None:
    data = canonical_json(obj).decode("ascii")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data)
        fh.write("\n")
