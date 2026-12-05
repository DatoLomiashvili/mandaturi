"""Signing and verifying open and closed mandates (ES256 JWTs).

Security properties this module enforces:
- The algorithm is pinned to ES256. Tokens with alg "none", HS256 etc. are rejected,
  which closes the classic algorithm-confusion attacks.
- Verification keys never come from the token. The open mandate's key is looked up
  in control's own registry of trusted user keys (by kid); the closed mandate's key
  is the cnf key inside the already-verified open mandate.
- Each token type has its own "typ" header (explicit typing, RFC 8725 section 3.11),
  so an open mandate cannot be passed off as a closed one or the other way round.
- PyJWT's own exp/nbf checks are switched off on purpose: the policy engine checks
  the time window itself (rule 2), so an expired mandate is reported as
  mandate_expired, not as bad_signature.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from pydantic import ValidationError

from .canonical import canonical_json
from .models import ClosedMandate, EcPublicJwk, OpenMandate

ALGORITHM = "ES256"
OPEN_TYP = "mandaturi-open+jwt"
CLOSED_TYP = "mandaturi-closed+jwt"
APPROVAL_TYP = "mandaturi-approval+jwt"  # user approves/denies one "ask"
REVOKE_TYP = "mandaturi-revoke+jwt"  # user revokes a mandate (kill switch)
REFUND_TYP = "mandaturi-refund+jwt"  # user asks for money back on one payment
ENDORSE_TYP = "mandaturi-key-endorse+jwt"  # an existing user key endorses a new one

_DECODE_OPTIONS = {
    "verify_signature": True,
    "verify_exp": False,  # rule 2 in the policy engine
    "verify_nbf": False,  # rule 2 in the policy engine
    "verify_iat": False,
    "verify_aud": False,
    "verify_iss": False,
}


class MandateError(Exception):
    """A mandate could not be authenticated or parsed. Always maps to bad_signature."""


@dataclass(frozen=True)
class TrustedUserKey:
    user_id: str
    public_key: ec.EllipticCurvePublicKey


# ---------- keys ----------


def generate_private_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def public_jwk(key: ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey) -> EcPublicJwk:
    public = key.public_key() if isinstance(key, ec.EllipticCurvePrivateKey) else key
    if not isinstance(public.curve, ec.SECP256R1):
        raise ValueError("only P-256 keys are supported")
    d = ECAlgorithm.to_jwk(public, as_dict=True)
    return EcPublicJwk(kty=d["kty"], crv=d["crv"], x=d["x"], y=d["y"])


def jwk_to_public_key(jwk: EcPublicJwk) -> ec.EllipticCurvePublicKey:
    key = ECAlgorithm.from_jwk(jwk.model_dump())
    if not isinstance(key, ec.EllipticCurvePublicKey):  # defence in depth; schema already forbids 'd'
        raise MandateError("cnf must hold a public key")
    return key


def jwk_thumbprint(jwk: EcPublicJwk) -> str:
    """RFC 7638 thumbprint, used as the kid of a user's key."""
    required = {"crv": jwk.crv, "kty": jwk.kty, "x": jwk.x, "y": jwk.y}
    digest = hashlib.sha256(canonical_json(required)).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def trusted_key_entry(user_id: str, key: ec.EllipticCurvePublicKey) -> tuple[str, TrustedUserKey]:
    """Build one (kid, entry) pair for the trusted-user-key registry."""
    return jwk_thumbprint(public_jwk(key)), TrustedUserKey(user_id=user_id, public_key=key)


# ---------- signing ----------


def sign_open_mandate(mandate: OpenMandate, user_key: ec.EllipticCurvePrivateKey) -> str:
    kid = jwk_thumbprint(public_jwk(user_key))
    return jwt.encode(
        mandate.model_dump(mode="json"),
        user_key,
        algorithm=ALGORITHM,
        headers={"typ": OPEN_TYP, "kid": kid},
    )


def sign_closed_mandate(mandate: ClosedMandate, agent_key: ec.EllipticCurvePrivateKey) -> str:
    return jwt.encode(
        mandate.model_dump(mode="json"),
        agent_key,
        algorithm=ALGORITHM,
        headers={"typ": CLOSED_TYP},
    )


# ---------- verification ----------


def _decode(token: str, key: ec.EllipticCurvePublicKey, typ: str) -> dict[str, Any]:
    try:
        complete = jwt.decode_complete(token, key, algorithms=[ALGORITHM], options=_DECODE_OPTIONS)
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise MandateError(f"signature check failed: {exc}") from exc
    if complete["header"].get("typ") != typ:
        raise MandateError(f"wrong token type, expected {typ}")
    return complete["payload"]


def _user_key_for(token: str, trusted_user_keys: Mapping[str, TrustedUserKey]) -> TrustedUserKey:
    try:
        header = jwt.get_unverified_header(token)  # only to pick the key; trusted after verify
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise MandateError("malformed token") from exc
    kid = header.get("kid")
    if not isinstance(kid, str) or kid not in trusted_user_keys:
        raise MandateError("unknown signing key")
    return trusted_user_keys[kid]


def verify_open_mandate(token: str, trusted_user_keys: Mapping[str, TrustedUserKey]) -> OpenMandate:
    trusted = _user_key_for(token, trusted_user_keys)
    payload = _decode(token, trusted.public_key, OPEN_TYP)
    try:
        mandate = OpenMandate.model_validate(payload)
    except ValidationError as exc:
        raise MandateError("open mandate does not match the schema") from exc
    if mandate.user_id != trusted.user_id:
        raise MandateError("mandate signed with another user's key")
    return mandate


def verify_closed_mandate(token: str, open_mandate: OpenMandate) -> ClosedMandate:
    agent_key = jwk_to_public_key(open_mandate.cnf.jwk)
    payload = _decode(token, agent_key, CLOSED_TYP)
    try:
        closed = ClosedMandate.model_validate(payload)
    except ValidationError as exc:
        raise MandateError("closed mandate does not match the schema") from exc
    if closed.mandate_id != open_mandate.mandate_id:
        raise MandateError("closed mandate belongs to a different open mandate")
    return closed


# ---------- other statements signed by the user's key ----------


def sign_user_statement(claims: dict[str, Any], user_key: ec.EllipticCurvePrivateKey, typ: str) -> str:
    kid = jwk_thumbprint(public_jwk(user_key))
    return jwt.encode(claims, user_key, algorithm=ALGORITHM, headers={"typ": typ, "kid": kid})


def verify_user_statement(
    token: str, trusted_user_keys: Mapping[str, TrustedUserKey], typ: str
) -> tuple[dict[str, Any], TrustedUserKey]:
    """Verify a small statement (approval, revocation, key endorsement) signed by a user key.
    Returns the claims and the key entry, so the caller can check the key's owner."""
    trusted = _user_key_for(token, trusted_user_keys)
    return _decode(token, trusted.public_key, typ), trusted


def unverified_claims(token: str) -> dict[str, Any]:
    """Read claims WITHOUT verifying. Only for choosing what to fetch; never for deciding."""
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise MandateError("malformed token") from exc
    if not isinstance(claims, dict):
        raise MandateError("malformed token")
    return claims
