"""The agent's own key and the closed mandate it signs.

The private key is generated on first start and kept in AGENT_KEY_PATH (a volume),
readable only by the agent process. Only the public key ever leaves the container.
The cart hash is computed here, from the checkout the agent was shown, with the same
documented canonicalisation as control (sorted keys, compact, UTF-8, ints only).
"""

from __future__ import annotations

import base64

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

CLOSED_TYP = "mandaturi-closed+jwt"


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def cart_hash(checkout: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(checkout)).hexdigest()


def load_or_create_key(path: str | None) -> ec.EllipticCurvePrivateKey:
    if not path:
        return ec.generate_private_key(ec.SECP256R1())
    p = Path(path)
    if p.exists():
        key = serialization.load_pem_private_key(p.read_bytes(), password=None)
        assert isinstance(key, ec.EllipticCurvePrivateKey)
        return key
    key = ec.generate_private_key(ec.SECP256R1())
    p.parent.mkdir(parents=True, exist_ok=True)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return key


def public_jwk(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    d = ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {"kty": d["kty"], "crv": d["crv"], "x": d["x"], "y": d["y"]}


def jwk_kid(jwk: dict[str, str]) -> str:
    """RFC 7638 thumbprint of a P-256 public key: the id control knows the key by."""
    canonical = json.dumps({"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"], "y": jwk["y"]},
                           separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode()


def sign_closed_mandate(key: ec.EllipticCurvePrivateKey, mandate_id: str, checkout: dict[str, Any],
                        payment_method: str, iat: int) -> tuple[str, str]:
    h = cart_hash(checkout)
    claims = {
        "mandate_id": mandate_id,
        "merchant": checkout["merchant"],
        "checkout_id": checkout["checkout_id"],
        "cart_hash": h,
        "total": checkout["total"],
        "payment_method": payment_method,
        "iat": iat,
    }
    return jwt.encode(claims, key, algorithm="ES256", headers={"typ": CLOSED_TYP}), h
