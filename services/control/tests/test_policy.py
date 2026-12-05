"""The ten policy rows (plus 4a), one class per row, then ordering and purity.

Base world: budget 200,00 ₾, auto limit 50,00 ₾, categories books+stationery,
merchants tsignebi+teqnika, methods card+credit, credit needs a human.
Base checkout: 25,00 ₾ at tsignebi, paid by card -> allow.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re

import jwt
import pytest
from pydantic import ValidationError

from app import reasons
from app.mandates import OPEN_TYP, generate_private_key, public_jwk, trusted_key_entry
from app.policy import Decision, decide
from app.canonical import canonical_json
from app.models import cart_hash, checkout_for_agent
from app.reasons import ReasonCode

from .conftest import HOUR, World


def run(world: World, open_tok: str, closed_tok: str, checkout, spent: int = 0, now: int | None = None) -> Decision:
    return decide(
        open_tok, closed_tok, checkout, spent,
        trusted_user_keys=world.trusted, now=world.now if now is None else now,
    )


def b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


# ---------------------------------------------------------------- row 1


class TestRow1BadSignature:
    def expect_block(self, d: Decision) -> None:
        assert d.decision == "block"
        assert d.reason_code == ReasonCode.BAD_SIGNATURE

    def test_open_mandate_signed_by_unknown_key(self, world):
        mandate = world.open_mandate()
        open_tok = world.sign_open(mandate, key=generate_private_key())
        _, closed_tok, co = world.tokens(mandate=mandate)
        self.expect_block(run(world, open_tok, closed_tok, co))

    def test_open_mandate_signed_with_another_users_key(self, world):
        other_user_key = generate_private_key()
        kid, entry = trusted_key_entry("user-2", other_user_key.public_key())
        trusted = {**world.trusted, kid: entry}
        mandate = world.open_mandate()  # claims user-1
        open_tok = world.sign_open(mandate, key=other_user_key)
        _, closed_tok, co = world.tokens(mandate=mandate)
        d = decide(open_tok, closed_tok, co, 0, trusted_user_keys=trusted, now=world.now)
        self.expect_block(d)

    def test_closed_mandate_not_signed_by_cnf_key(self, world):
        co = world.checkout()
        closed = world.closed_for(co)
        open_tok = world.sign_open()
        closed_tok = world.sign_closed(closed, key=generate_private_key())
        self.expect_block(run(world, open_tok, closed_tok, co))

    def test_closed_mandate_payload_tampered(self, world):
        open_tok, closed_tok, co = world.tokens()
        header, payload, sig = closed_tok.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
        claims["total"] = 1  # try to pay less than signed
        forged = f"{header}.{b64(claims)}.{sig}"
        self.expect_block(run(world, open_tok, forged, co))

    def test_alg_none_rejected(self, world):
        open_tok, _, co = world.tokens()
        closed = world.closed_for(co).model_dump(mode="json")
        unsigned = f"{b64({'alg': 'none', 'typ': 'mandaturi-closed+jwt'})}.{b64(closed)}."
        self.expect_block(run(world, open_tok, unsigned, co))

    def test_hs256_with_public_key_rejected(self, world):
        open_tok, _, co = world.tokens()
        closed = world.closed_for(co).model_dump(mode="json")
        # classic confusion attack: HMAC "signed" with the public key as the secret
        # (built by hand, because PyJWT itself refuses to produce such a token)
        secret = json.dumps(public_jwk(world.agent_key).model_dump()).encode()
        signing_input = f"{b64({'alg': 'HS256', 'typ': 'mandaturi-closed+jwt'})}.{b64(closed)}"
        mac = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
        forged = f"{signing_input}.{base64.urlsafe_b64encode(mac).rstrip(b'=').decode()}"
        self.expect_block(run(world, open_tok, forged, co))

    def test_wrong_token_type_rejected(self, world):
        open_tok, _, co = world.tokens()
        closed = world.closed_for(co)
        wrong_typ = jwt.encode(closed.model_dump(mode="json"), world.agent_key, algorithm="ES256", headers={"typ": OPEN_TYP})
        self.expect_block(run(world, open_tok, wrong_typ, co))

    def test_closed_mandate_for_another_open_mandate(self, world):
        co = world.checkout()
        open_tok = world.sign_open()
        closed = world.closed_for(co, mandate_id="m-999")
        self.expect_block(run(world, open_tok, world.sign_closed(closed), co))

    def test_closed_mandate_with_extra_claim(self, world):
        open_tok, _, co = world.tokens()
        claims = world.closed_for(co).model_dump(mode="json") | {"note": "please approve"}
        tok = jwt.encode(claims, world.agent_key, algorithm="ES256", headers={"typ": "mandaturi-closed+jwt"})
        self.expect_block(run(world, open_tok, tok, co))

    @pytest.mark.parametrize("garbage", ["", "not-a-jwt", "a.b.c"])
    def test_garbage(self, world, garbage):
        open_tok, closed_tok, co = world.tokens()
        self.expect_block(run(world, garbage, closed_tok, co))
        self.expect_block(run(world, open_tok, garbage, co))


# ---------------------------------------------------------------- row 2


class TestRow2Expiry:
    def test_expired_at_exp(self, world):
        open_tok, closed_tok, co = world.tokens()
        exp = world.open_mandate().exp
        d = run(world, open_tok, closed_tok, co, now=exp)  # exp itself is already invalid
        assert d == Decision("block", ReasonCode.MANDATE_EXPIRED, reasons.mandate_expired())

    def test_not_yet_valid(self, world):
        open_tok, closed_tok, co = world.tokens()
        nbf = world.open_mandate().nbf
        d = run(world, open_tok, closed_tok, co, now=nbf - 1)
        assert d == Decision("block", ReasonCode.MANDATE_EXPIRED, reasons.mandate_not_yet_valid())

    def test_valid_from_nbf(self, world):
        open_tok, closed_tok, co = world.tokens()
        assert run(world, open_tok, closed_tok, co, now=world.open_mandate().nbf).decision == "allow"


# ---------------------------------------------------------------- row 2a


class TestRow2aRevoked:
    def test_revoked_blocks(self, world):
        open_tok, closed_tok, co = world.tokens()
        d = decide(open_tok, closed_tok, co, 0, trusted_user_keys=world.trusted, now=world.now, revoked=True)
        assert d == Decision("block", ReasonCode.MANDATE_REVOKED, reasons.mandate_revoked())

    def test_expiry_reported_before_revocation(self, world):
        open_tok, closed_tok, co = world.tokens()
        d = decide(open_tok, closed_tok, co, 0, trusted_user_keys=world.trusted,
                   now=world.open_mandate().exp, revoked=True)
        assert d.reason_code == ReasonCode.MANDATE_EXPIRED


# ---------------------------------------------------------------- row 3


class TestRow3Merchant:
    def test_unknown_merchant_blocked(self, world):
        co = world.checkout(merchant="sxva-maghazia")
        open_tok, closed_tok, co = world.tokens(checkout=co)
        d = run(world, open_tok, closed_tok, co)
        assert (d.decision, d.reason_code) == ("block", ReasonCode.MERCHANT_NOT_ALLOWED)
        assert "sxva-maghazia" in d.reason_text_ka

    def test_second_allowed_merchant_ok(self, world):
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(merchant="teqnika"))
        assert run(world, open_tok, closed_tok, co).decision == "allow"


# ---------------------------------------------------------------- row 4


class TestRow4Category:
    def test_one_bad_line_blocks_the_cart(self, world):
        lines = [
            {"sku": "bk-101", "title": "წიგნი", "category": "books", "quantity": 1, "unit_price": 1_000},
            {"sku": "el-1", "title": "ყურსასმენი", "category": "electronics", "quantity": 1, "unit_price": 900},
        ]
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(lines=lines))
        d = run(world, open_tok, closed_tok, co)
        assert (d.decision, d.reason_code) == ("block", ReasonCode.CATEGORY_NOT_ALLOWED)
        assert "ელექტრონიკა" in d.reason_text_ka

    def test_any_category_lets_every_category_through(self, world):
        lines = [{"sku": "el-1", "title": "ყურსასმენი", "category": "electronics", "quantity": 1, "unit_price": 900}]
        m = world.open_mandate(allowed_categories=(), any_category=True)
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(lines=lines), mandate=m)
        assert run(world, open_tok, closed_tok, co).decision == "allow"

    def test_any_category_keeps_the_other_rows(self, world):
        # "any category" lifts row 4 only: the shop list still holds
        lines = [{"sku": "el-1", "title": "ყურსასმენი", "category": "electronics", "quantity": 1, "unit_price": 900}]
        m = world.open_mandate(allowed_categories=(), any_category=True)
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(merchant="sxva", lines=lines), mandate=m)
        assert run(world, open_tok, closed_tok, co).reason_code == ReasonCode.MERCHANT_NOT_ALLOWED

    @pytest.mark.parametrize("cats,anyc", [((), False), (("books",), True)])
    def test_categories_or_any_never_both_or_neither(self, world, cats, anyc):
        with pytest.raises(ValidationError):
            world.open_mandate(allowed_categories=cats, any_category=anyc)


# ---------------------------------------------------------------- row 4a


class TestRow4aPaymentMethod:
    def test_method_not_in_mandate_blocked(self, world):
        mandate = world.open_mandate(allowed_payment_methods=["card"])
        open_tok, closed_tok, co = world.tokens(mandate=mandate, payment_method="credit")
        d = run(world, open_tok, closed_tok, co)
        assert (d.decision, d.reason_code) == ("block", ReasonCode.PAYMENT_METHOD_NOT_ALLOWED)


# ---------------------------------------------------------------- row 5


class TestRow5Currency:
    def test_usd_checkout_blocked(self, world):
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(currency="USD"))
        d = run(world, open_tok, closed_tok, co)
        assert (d.decision, d.reason_code) == ("block", ReasonCode.CURRENCY_MISMATCH)


# ---------------------------------------------------------------- row 6


class TestRow6CartChanged:
    def expect(self, d: Decision) -> None:
        assert (d.decision, d.reason_code) == ("block", ReasonCode.CART_CHANGED)

    def test_price_changed_after_agent_signed(self, world):
        signed = world.checkout()
        open_tok, closed_tok, _ = world.tokens(checkout=signed)
        lines = [l.model_dump() for l in signed.lines]
        lines[0]["unit_price"] += 500
        now_at_shop = world.checkout(lines=lines)
        self.expect(run(world, open_tok, closed_tok, now_at_shop))

    def test_line_added_after_agent_signed(self, world):
        signed = world.checkout()
        open_tok, closed_tok, _ = world.tokens(checkout=signed)
        lines = [l.model_dump() for l in signed.lines] + [
            {"sku": "bk-2", "title": "წიგნი 2", "category": "books", "quantity": 1, "unit_price": 100}
        ]
        self.expect(run(world, open_tok, closed_tok, world.checkout(lines=lines)))

    def test_signed_total_differs_from_checkout(self, world):
        open_tok, closed_tok, co = world.tokens(total=100)  # right hash, wrong total
        self.expect(run(world, open_tok, closed_tok, co))

    def test_signed_checkout_id_differs(self, world):
        open_tok, closed_tok, co = world.tokens(checkout_id="co-other")
        self.expect(run(world, open_tok, closed_tok, co))

    def test_signed_merchant_differs(self, world):
        open_tok, closed_tok, co = world.tokens(merchant="teqnika")  # shop is tsignebi
        self.expect(run(world, open_tok, closed_tok, co))


# ---------------------------------------------------------------- row 7


class TestRow7Budget:
    def test_over_budget_blocked(self, world):
        open_tok, closed_tok, co = world.tokens()  # 2 500
        d = run(world, open_tok, closed_tok, co, spent=17_501)
        assert (d.decision, d.reason_code) == ("block", ReasonCode.BUDGET_EXCEEDED)
        assert "175,01" in d.reason_text_ka and "25,00" in d.reason_text_ka and "200,00" in d.reason_text_ka

    def test_exactly_hitting_budget_allowed(self, world):
        open_tok, closed_tok, co = world.tokens()
        assert run(world, open_tok, closed_tok, co, spent=17_500).decision == "allow"

    def test_negative_spent_is_a_programming_error(self, world):
        open_tok, closed_tok, co = world.tokens()
        with pytest.raises(ValueError):
            run(world, open_tok, closed_tok, co, spent=-1)


# ---------------------------------------------------------------- row 8


class TestRow8Credit:
    def test_credit_asks_human(self, world):
        open_tok, closed_tok, co = world.tokens(payment_method="credit")
        d = run(world, open_tok, closed_tok, co)
        assert d == Decision("ask", ReasonCode.CREDIT_REQUIRES_HUMAN, reasons.credit_requires_human())

    def test_credit_without_flag_follows_normal_rules(self, world):
        mandate = world.open_mandate(credit_requires_human=False)
        open_tok, closed_tok, co = world.tokens(mandate=mandate, payment_method="credit")
        assert run(world, open_tok, closed_tok, co).decision == "allow"


# ---------------------------------------------------------------- row 9


class TestRow9AutoLimit:
    def big(self, world, price: int):
        lines = [{"sku": "bk-9", "title": "ენციკლოპედია", "category": "books", "quantity": 1, "unit_price": price}]
        return world.checkout(lines=lines)

    def test_above_limit_asks(self, world):
        open_tok, closed_tok, co = world.tokens(checkout=self.big(world, 5_001))
        d = run(world, open_tok, closed_tok, co)
        assert (d.decision, d.reason_code) == ("ask", ReasonCode.OVER_AUTO_LIMIT)
        assert "50,01" in d.reason_text_ka and "50,00" in d.reason_text_ka

    def test_exactly_at_limit_allowed(self, world):
        open_tok, closed_tok, co = world.tokens(checkout=self.big(world, 5_000))
        assert run(world, open_tok, closed_tok, co).decision == "allow"


# ---------------------------------------------------------------- row 10


class TestRow10Allow:
    def test_happy_path(self, world):
        open_tok, closed_tok, co = world.tokens()
        assert run(world, open_tok, closed_tok, co) == Decision(
            "allow", ReasonCode.WITHIN_MANDATE, reasons.within_mandate()
        )


# ---------------------------------------------------------------- order and purity


class TestOrdering:
    def test_expiry_beats_merchant(self, world):
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(merchant="sxva"))
        d = run(world, open_tok, closed_tok, co, now=world.now + 48 * HOUR)
        assert d.reason_code == ReasonCode.MANDATE_EXPIRED

    def test_merchant_beats_category(self, world):
        lines = [{"sku": "el-1", "title": "ტელეფონი", "category": "electronics", "quantity": 1, "unit_price": 900}]
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(merchant="sxva", lines=lines))
        assert run(world, open_tok, closed_tok, co).reason_code == ReasonCode.MERCHANT_NOT_ALLOWED

    def test_cart_changed_beats_budget(self, world):
        open_tok, closed_tok, co = world.tokens(total=1)
        assert run(world, open_tok, closed_tok, co, spent=20_000).reason_code == ReasonCode.CART_CHANGED

    def test_block_beats_ask(self, world):
        # over the auto limit AND over budget: the human is never asked about a blocked cart
        lines = [{"sku": "bk-9", "title": "ენციკლოპედია", "category": "books", "quantity": 1, "unit_price": 9_000}]
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(lines=lines))
        assert run(world, open_tok, closed_tok, co, spent=15_000).reason_code == ReasonCode.BUDGET_EXCEEDED

    def test_credit_reason_beats_limit_reason(self, world):
        lines = [{"sku": "bk-9", "title": "ენციკლოპედია", "category": "books", "quantity": 1, "unit_price": 9_000}]
        open_tok, closed_tok, co = world.tokens(checkout=world.checkout(lines=lines), payment_method="credit")
        assert run(world, open_tok, closed_tok, co).reason_code == ReasonCode.CREDIT_REQUIRES_HUMAN


class TestPurity:
    def test_same_inputs_same_output(self, world):
        open_tok, closed_tok, co = world.tokens()
        assert run(world, open_tok, closed_tok, co) == run(world, open_tok, closed_tok, co)

    def test_decision_is_a_plain_triple(self, world):
        open_tok, closed_tok, co = world.tokens()
        decision, code, text = run(world, open_tok, closed_tok, co)
        assert (decision, code) == ("allow", "within_mandate")


GEORGIAN = re.compile(r"[ა-ჿ]")


@pytest.mark.parametrize(
    "text",
    [
        reasons.bad_signature(), reasons.mandate_expired(), reasons.mandate_revoked(), reasons.mandate_not_yet_valid(),
        reasons.merchant_not_allowed("x"), reasons.category_not_allowed("x"),
        reasons.payment_method_not_allowed("credit"), reasons.currency_mismatch("USD", "GEL"),
        reasons.cart_changed(), reasons.budget_exceeded(1, 2, 3), reasons.credit_requires_human(),
        reasons.over_auto_limit(2, 1), reasons.within_mandate(), reasons.delivery_not_in_mandate(),
    ],
)
def test_every_reason_text_is_georgian(text):
    assert GEORGIAN.search(text)


def test_reason_code_count_matches_policy_rows():
    # 10 rows + 2a + 4a + 4b + 4c; a new code must come with a new row and new tests
    assert len(ReasonCode) == 14


# ---------------------------------------------------------------- row 4c: the signed delivery address

HOME = {"label": "სახლი", "recipient": "ნინო ბერიძე", "phone": "+995 555 12 34 56", "country": "GE",
        "city": "თბილისი", "line1": "ჭავჭავაძის გამზ. 12, ბ. 4"}
WAREHOUSE = {"label": "აშშ საწყობი", "recipient": "Nino Beridze", "phone": "+995555123456", "country": "US",
             "region": "DE", "city": "Wilmington", "line1": "100 Carrier Way", "line2": "Suite GE-48213",
             "postal_code": "19801"}


class TestRow4cDelivery:
    def test_same_address_is_allowed(self, world):
        m = world.open_mandate(delivery=HOME)
        d = run(world, *world.tokens(world.checkout(delivery=HOME), m))
        assert d.decision == "allow"

    def test_an_address_abroad_is_fine_when_signed(self, world):
        m = world.open_mandate(delivery=WAREHOUSE)
        assert run(world, *world.tokens(world.checkout(delivery=WAREHOUSE), m)).decision == "allow"

    @pytest.mark.parametrize("change", [
        {"line1": "სხვა ქუჩა 1"}, {"recipient": "სხვა ადამიანი"}, {"phone": "+995 599 00 00 00"},
        {"country": "AM"}, {"line2": "Suite 1"}, {"note": "კარი ღიაა"},
    ])
    def test_any_change_to_the_address_blocks(self, world, change):
        m = world.open_mandate(delivery=HOME)
        d = run(world, *world.tokens(world.checkout(delivery=HOME | change), m))
        assert (d.decision, d.reason_code) == ("block", ReasonCode.DELIVERY_NOT_IN_MANDATE)

    def test_a_cart_without_the_address_blocks(self, world):
        m = world.open_mandate(delivery=HOME)
        d = run(world, *world.tokens(world.checkout(), m))
        assert d.reason_code == ReasonCode.DELIVERY_NOT_IN_MANDATE

    def test_an_address_the_user_never_gave_blocks(self, world):
        d = run(world, *world.tokens(world.checkout(delivery=HOME)))  # mandate has no delivery
        assert d.reason_code == ReasonCode.DELIVERY_NOT_IN_MANDATE

    def test_address_comes_before_payment_method(self, world):
        m = world.open_mandate(delivery=HOME, allowed_payment_methods=["card"])
        d = run(world, *world.tokens(world.checkout(delivery=WAREHOUSE), m, payment_method="credit"))
        assert d.reason_code == ReasonCode.DELIVERY_NOT_IN_MANDATE


class TestDeliveryInTheCartHash:
    def test_a_cart_without_delivery_hashes_as_before(self, world):
        co = world.checkout()
        legacy = co.model_dump(mode="json")
        legacy.pop("delivery")
        assert cart_hash(co) == "sha256:" + hashlib.sha256(canonical_json(legacy)).hexdigest()

    def test_the_agent_sees_a_digest_and_signs_it(self, world):
        co = world.checkout(delivery=HOME)
        seen = checkout_for_agent(co)
        text = json.dumps(seen, ensure_ascii=False)
        assert "ჭავჭავაძის" not in text and "555" not in text and "ნინო" not in text
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", seen["delivery"])
        # the agent hashes exactly what it was shown (services/agent/app/signing.py)
        assert cart_hash(co) == "sha256:" + hashlib.sha256(canonical_json(seen)).hexdigest()

    def test_a_different_address_is_a_different_cart(self, world):
        assert cart_hash(world.checkout(delivery=HOME)) != cart_hash(world.checkout(delivery=HOME | {"line1": "x"}))

    @pytest.mark.parametrize("bad", [{"phone": "call me"}, {"country": "Georgia"}, {"city": ""}, {"extra": "x"}])
    def test_malformed_addresses_are_rejected(self, world, bad):
        with pytest.raises(ValidationError):
            world.open_mandate(delivery=HOME | bad)
