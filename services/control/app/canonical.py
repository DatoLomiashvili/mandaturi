"""Canonical JSON and hashing, shared by cart hashes and the audit chain.

The data we hash contains only strings, integers, booleans, null, lists and
objects. There are no floats (all money is integer tetri), so sorted-key compact
JSON produces the same bytes as RFC 8785 (JCS) for our inputs. Any other
implementation (for example the agent) can reproduce the hash with:

    sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8"))
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
