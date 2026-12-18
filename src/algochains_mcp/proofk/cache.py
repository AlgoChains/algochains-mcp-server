"""Content-addressed verdict cache for proofk certificates.

One file per (kernel version, contract digest, request digest, requested claim), named by the
SHA-256 of those four. Like AnTT's declaration cache it is an optimisation, never an authority:
every hit is rechecked by the kernel before it is returned, and any malformed, stale or
mismatching entry is ignored (fail closed). Nothing is ever deleted.

The cache folder is `SK_PROOFK_CACHE_DIR` if set, else `<SK_DATA_DIR>/proofk/cache` (so tests,
which point SK_DATA_DIR at a tmp folder, never touch the real data directory).
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from . import kernel
from .wire import WireError, canonical_json, digest_bytes, digest_obj, load_json


def default_cache_dir() -> Path:
    env = os.environ.get("SK_PROOFK_CACHE_DIR")
    if env:
        return Path(env)
    data_dir = os.environ.get("SK_DATA_DIR") or "data"
    return Path(data_dir) / "proofk" / "cache"


def cache_key(contract_digest: str, request_digest: str, claim: str) -> str:
    return digest_obj(
        {
            "kernel": kernel.KERNEL_VERSION,
            "contract": contract_digest,
            "request": request_digest,
            "claim": claim,
        }
    )


def _entry_path(cache_dir: Path, key: str) -> Path:
    return cache_dir / (key + ".json")


def load(cache_dir: Path, key: str, *, recheck=None) -> dict | None:
    """Return the cached certificate when it matches `key` and (if given) rechecks; else None."""
    path = _entry_path(cache_dir, key)
    try:
        doc = load_json(path)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("cache_key") != key:
        return None
    cert = doc.get("certificate")
    if not isinstance(cert, dict):
        return None
    if recheck is not None:
        try:
            report = recheck(cert)
        except Exception:
            return None
        if not report.get("accepted"):
            return None
    return cert


def store(cache_dir: Path, key: str, certificate: dict) -> str:
    """Atomically write one cache entry; returns its path. Never deletes anything."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _entry_path(cache_dir, key)
    doc = {"cache_key": key, "certificate": certificate}
    tmp = cache_dir / (".%s.%s.tmp" % (key, secrets.token_hex(6)))
    try:
        tmp.write_bytes(canonical_json(doc) + b"\n")
        os.replace(tmp, path)
    except WireError:
        raise
    return str(path)
