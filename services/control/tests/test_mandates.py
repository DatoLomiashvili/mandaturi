"""Mandate schemas, signing round-trips, cart hashing and money formatting."""

from __future__ import annotations

import jwt
import pytest
from pydantic import ValidationError

from app.mandates import (
    CLOSED_TYP,
    OPEN_TYP,
    MandateError,
    jwk_thumbprint,
    public_jwk,
    verify_closed_mandate,
    verify_open_mandate,
)
from app.models import Checkout, EcPublicJwk, cart_hash
from app.money import format_gel


class TestSigning:
    def test_open_round_trip(self, world):
        mandate = world.open_mandate()
        token = world.sign_open(mandate)
        assert verify_open_mandate(token, world.trusted) == mandate

    def test_open_header(self, world):
        header = jwt.get_unverified_header(world.sign_open())
        assert header["alg"] == "ES256"
        assert header["typ"] == OPEN_TYP
        assert header["kid"] == jwk_thumbprint(public_jwk(world.user_key))

    def test_closed_round_trip(self, world):
        mandate = world.open_mandate()
        closed = world.closed_for(world.checkout(), mandate)
        token = world.sign_closed(closed)
        assert jwt.get_unverified_header(token)["typ"] == CLOSED_TYP
        assert verify_closed_mandate(token, mandate) == closed

    def test_closed_verified_only_against_cnf(self, world):
        # A closed mandate signed by the user's key (not the agent's) is rejected
        mandate = world.open_mandate()
        closed = world.closed_for(world.checkout(), mandate)
        with pytest.raises(MandateError):
            verify_closed_mandate(world.sign_closed(closed, key=world.user_key), mandate)

    def test_expired_mandate_still_verifies_here(self, world):
        # Time is rule 2's job, so the error says "expired", not "bad signature"
        mandate = world.open_mandate(nbf=1, exp=2)
        assert verify_open_mandate(world.sign_open(mandate), world.trusted) == mandate


class TestOpenMandateSchema:
    def test_private_key_in_cnf_rejected(self, world):
        jwk = public_jwk(world.agent_key).model_dump() | {"d": "A" * 43}
        with pytest.raises(ValidationError):
            EcPublicJwk.model_validate(jwk)

    def test_auto_limit_above_budget_rejected(self, world):
        with pytest.raises(ValidationError):
            world.open_mandate(budget_total=1_000, auto_limit_per_purchase=2_000)

    def test_nbf_after_exp_rejected(self, world):
        with pytest.raises(ValidationError):
            world.open_mandate(nbf=10, exp=10)

    @pytest.mark.parametrize("bad", [100.5, "10000", True])
    def test_money_must_be_int_tetri(self, world, bad):
        with pytest.raises(ValidationError):
            world.open_mandate(budget_total=bad)

    def test_extra_field_rejected(self, world):
        with pytest.raises(ValidationError):
            world.open_mandate(admin=True)

    def test_only_gel(self, world):
        with pytest.raises(ValidationError):
            world.open_mandate(currency="USD")

    def test_unknown_payment_method_rejected(self, world):
        with pytest.raises(ValidationError):
            world.open_mandate(allowed_payment_methods=["crypto"])


class TestCheckout:
    def test_total_must_equal_lines(self, world):
        with pytest.raises(ValidationError):
            world.checkout(total=1)

    def test_extra_field_rejected(self, world):
        with pytest.raises(ValidationError):
            world.checkout(discount_code="FREE")

    def test_hash_ignores_key_order(self, world):
        co = world.checkout()
        data = co.model_dump(mode="json")
        reordered = {k: data[k] for k in reversed(list(data))}
        assert cart_hash(Checkout.model_validate(reordered)) == cart_hash(co)

    def test_hash_changes_with_any_field(self, world):
        base = world.checkout()
        assert cart_hash(world.checkout(checkout_id="co-002")) != cart_hash(base)
        assert cart_hash(world.checkout(merchant="teqnika")) != cart_hash(base)
        lines = [l.model_dump() for l in base.lines]
        lines[1]["quantity"] = 3
        assert cart_hash(world.checkout(lines=lines)) != cart_hash(base)

    def test_hash_format(self, world):
        h = cart_hash(world.checkout())
        assert h.startswith("sha256:") and len(h) == 7 + 64


@pytest.mark.parametrize(
    "tetri, text",
    [(0, "0,00 ₾"), (5, "0,05 ₾"), (2_500, "25,00 ₾"), (125_000, "1 250,00 ₾")],
)
def test_format_gel(tetri, text):
    assert format_gel(tetri) == text
