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
    ITEM_NOT_IN_MANDATE = "item_not_in_mandate"  # rule 4b (exact items, DECISIONS D44)
    DELIVERY_NOT_IN_MANDATE = "delivery_not_in_mandate"  # rule 4c (signed address, DECISIONS D52)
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
    from .taxonomy import LABELS

    return f"კალათაში არის პროდუქტი კატეგორიიდან „{LABELS.get(category, category)}“, რომელიც მანდატით ნებადართული არ არის."


def _options_text(options: dict[str, str]) -> str:
    return ", ".join(f"{k} {v}" for k, v in options.items()) or "ვარიანტის გარეშე"


def item_not_chosen(title: str) -> str:
    return f"კალათაში არის „{title}“, რომელიც შენ არ აგირჩევია."


def item_other_variant(title: str, chosen: dict[str, str], got: dict[str, str]) -> str:
    return f"„{title}“: შენ აირჩიე {_options_text(chosen)}, კალათაში კი არის {_options_text(got)}."


def item_too_many(title: str, chosen: int, got: int) -> str:
    return f"„{title}“: შენ {chosen} ცალი აირჩიე, კალათაში კი {got} არის."


def item_price_above(title: str, price: int, agreed: int) -> str:
    return f"„{title}“ ახლა {format_gel(price)} ღირს, შენ კი {format_gel(agreed)}-მდე დათანხმდი."


def delivery_not_in_mandate() -> str:
    return "მაღაზიის შეკვეთაში მიწოდების მისამართი არ ემთხვევა იმას, რაც შენ დაადასტურე."


def payment_method_not_allowed(method: str) -> str:
    label = PAYMENT_METHOD_KA.get(method, method)
    return f"გადახდის მეთოდი „{label}“ მანდატით ნებადართული არ არის."


def currency_mismatch(checkout_currency: str, mandate_currency: str) -> str:
    return f"შეკვეთის ვალუტა ({checkout_currency}) მანდატის ვალუტას ({mandate_currency}) არ ემთხვევა."


def cart_changed() -> str:
    return "კალათა შეიცვალა: მაღაზიაში ის აღარ ემთხვევა იმას, რასაც აგენტმა ხელი მოაწერა."


def budget_exceeded(spent: int, total: int, budget: int) -> str:
    left = max(0, budget - spent)
    return (
        f"კალათა {format_gel(total)}-ია, ბიუჯეტში კი {format_gel(left)} დარჩა "
        f"({format_gel(budget)}-დან {format_gel(spent)} უკვე დახარჯულია)."
    )


def credit_requires_human() -> str:
    return "განვადებით გადახდას შენი დასტური სჭირდება."


def over_auto_limit(total: int, limit: int) -> str:
    return (
        f"კალათა {format_gel(total)}-ია. დამოუკიდებლად აგენტს "
        f"{format_gel(limit)}-მდე შეუძლია."
    )


def over_auto_limit_together(total: int, recent: int, limit: int) -> str:
    return (
        f"კალათა {format_gel(total)}-ია, ამ მაღაზიაში კი აგენტმა ბოლო წუთებში თავად უკვე "
        f"{format_gel(recent)} გადაიხადა. ერთად ეს {format_gel(limit)}-იან ლიმიტს აჭარბებს."
    )


def within_mandate() -> str:
    return "კალათა მანდატში ჯდება. აგენტი იხდის დამოუკიდებლად."


# ---------- texts outside the policy engine (approvals, payments) ----------

APPROVAL_EXPIRED = "დასტურის ვადა (10 წუთი) ამოიწურა, ამიტომ შეძენა გაუქმდა."
APPROVAL_DENIED = "შეძენა არ დაადასტურე."
APPROVAL_APPROVED = "შეძენა დაადასტურე."
PAYMENT_APPROVED = "გადახდა წარმატებით შესრულდა."
PAYMENT_DECLINED = "ბანკმა გადახდა უარყო."
PAYMENT_EXPIRED = "ბანკიდან პასუხი არ მოვიდა და გადახდას ვადა გაუვიდა. თანხა არ ჩამოჭრილა."
PAYMENT_PENDING = "ბანკმა გადახდა მიიღო. პასუხს ველოდები."
REFUND_DONE = "ბანკმა თანხა დააბრუნა."
REFUND_REFUSED = "ბანკმა თანხის დაბრუნებაზე უარი თქვა."
REFUND_UNKNOWN = "დაბრუნების შედეგი ჯერ უცნობია — სტატუსი მოწმდება."
PAYMENT_UNKNOWN = "გადახდის შედეგი ჯერ უცნობია — სტატუსი მოწმდება."
