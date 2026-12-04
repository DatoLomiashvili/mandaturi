"""Reason codes (stable, English, for code and logs) and Georgian texts (for people).

Codes are the contract: tests, the audit log and the UI key on them.
Texts can be reworded at any time without touching the policy logic.
"""

from __future__ import annotations

from enum import StrEnum

from .money import format_gel


class ReasonCode(StrEnum):
    BAD_SIGNATURE = "bad_signature"  # rule 1
    MANDATE_EXPIRED = "mandate_expired"  # rule 2
    MANDATE_REVOKED = "mandate_revoked"  # rule 2a (kill switch, DECISIONS D21)
    MERCHANT_NOT_ALLOWED = "merchant_not_allowed"  # rule 3
    CATEGORY_NOT_ALLOWED = "category_not_allowed"  # rule 4
    PAYMENT_METHOD_NOT_ALLOWED = "payment_method_not_allowed"  # rule 4a (addition, DECISIONS D9)
    CURRENCY_MISMATCH = "currency_mismatch"  # rule 5
    CART_CHANGED = "cart_changed"  # rule 6
    BUDGET_EXCEEDED = "budget_exceeded"  # rule 7
    CREDIT_REQUIRES_HUMAN = "credit_requires_human"  # rule 8 (ask)
    OVER_AUTO_LIMIT = "over_auto_limit"  # rule 9 (ask)
    WITHIN_MANDATE = "within_mandate"  # rule 10 (allow)


PAYMENT_METHOD_KA = {"card": "ბარათი", "credit": "განვადება"}


def bad_signature() -> str:
    return "მანდატის ხელმოწერა ვერ გადამოწმდა, ამიტომ გადახდა დაიბლოკა."


def mandate_expired() -> str:
    return "მანდატს ვადა გაუვიდა, ამიტომ გადახდა დაიბლოკა."


def mandate_not_yet_valid() -> str:
    return "მანდატი ჯერ ძალაში არ შესულა, ამიტომ გადახდა დაიბლოკა."


def mandate_revoked() -> str:
    return "მანდატი გაუქმებულია, ამიტომ გადახდა დაიბლოკა."


def merchant_not_allowed(merchant: str) -> str:
    return f"მაღაზია „{merchant}“ მანდატით ნებადართული არ არის."


def category_not_allowed(category: str) -> str:
    return f"კალათაში არის პროდუქტი კატეგორიიდან „{category}“, რომელიც მანდატით ნებადართული არ არის."


def payment_method_not_allowed(method: str) -> str:
    label = PAYMENT_METHOD_KA.get(method, method)
    return f"გადახდის მეთოდი „{label}“ მანდატით ნებადართული არ არის."


def currency_mismatch(checkout_currency: str, mandate_currency: str) -> str:
    return f"შეკვეთის ვალუტა ({checkout_currency}) მანდატის ვალუტას ({mandate_currency}) არ ემთხვევა."


def cart_changed() -> str:
    return "კალათა შეიცვალა: აგენტის ხელმოწერილი შეკვეთა მაღაზიის ამჟამინდელ შეკვეთას აღარ ემთხვევა."


def budget_exceeded(spent: int, total: int, budget: int) -> str:
    return (
        f"შეკვეთა ბიუჯეტში აღარ ეტევა: ბიუჯეტია {format_gel(budget)}, "
        f"უკვე დახარჯულია {format_gel(spent)}, ეს შეკვეთა კი {format_gel(total)} ღირს."
    )


def credit_requires_human() -> str:
    return "განვადებით გადახდისთვის თქვენი დასტურია საჭირო."


def over_auto_limit(total: int, limit: int) -> str:
    return (
        f"შეკვეთის თანხა ({format_gel(total)}) აღემატება ავტომატური გადახდის ლიმიტს "
        f"({format_gel(limit)}), ამიტომ თქვენი დასტურია საჭირო."
    )


def within_mandate() -> str:
    return "გადახდა დაშვებულია: შეკვეთა მანდატის ყველა პირობას აკმაყოფილებს."


# ---------- texts outside the policy engine (approvals, payments) ----------

APPROVAL_EXPIRED = "დასტურის ვადა (10 წუთი) ამოიწურა, ამიტომ შეძენა გაუქმდა."
APPROVAL_DENIED = "თქვენ შეძენა არ დაადასტურეთ."
APPROVAL_APPROVED = "თქვენ შეძენა დაადასტურეთ."
PAYMENT_APPROVED = "გადახდა წარმატებით შესრულდა."
PAYMENT_DECLINED = "ბანკმა გადახდა უარყო."
PAYMENT_UNKNOWN = "გადახდის შედეგი ჯერ უცნობია — სტატუსი მოწმდება."
